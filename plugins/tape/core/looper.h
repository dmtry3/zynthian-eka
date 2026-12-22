// Звуковое ядро лупера: сетка 2×2, 4×4 или 6×6 партов и стерео-дорожек, запись, овердабы, undo/redo по слою,
// mute, reverse как лента, Free и Quantize, длина дорожки, RPO и ROP, Reset, парты и Lock.
// Без LV2. process() и всё с пометкой RT вызываются из аудиопотока: без выделения памяти,
// блокировок и системных вызовов. do_work() — из рабочего потока (LV2 worker).
#pragma once
#include <atomic>
#include <cstdint>
#include <mutex>
#include <string>

#include "peaks.h"
#include "pool.h"
#include "session.h"

namespace alp {

// Сетка: n партов по n дорожек, n = 2, 4 или 6 (меняется во время работы, по умолчанию 4).
// Память — под самую большую сетку. Дорожка k принадлежит парту k / n, место в парте k % n.
constexpr int kMaxSlots = 6;
constexpr int kTracks = kMaxSlots * kMaxSlots;
static_assert(kTracks == kSessionTracks, "session.h: kSessionTracks");
inline bool valid_grid(int n) { return n == 2 || n == 4 || n == 6; }
constexpr uint32_t kMaxUndo = 1024;  // записей undo на дорожку (дальше старые вливаются в основу)

enum class Cmd : uint8_t {
  Rec, Undo, Redo, ResetTrack, ResetAll, Mute, Reverse, TrackNext, TrackPrev, PlayStop, PartNext, PartPrev, Lock,
  Solo, FadeClear, Multiply
};

// Настройки (виджет настроек). Меняются в любой момент, применяются со следующего блока.
struct Settings {
  bool rop = false;           // false: RPO, true: ROP
  bool quantize = true;       // false: Free
  int length[kMaxSlots] = {0, 0, 0, 0, 0, 0};  // тактов, 0 = Free (по месту дорожки в парте)
  float fade_out_ms = 200.0f;  // mute
  float fade_in_ms = 200.0f;   // unmute
  float reverse_ms = 50.0f;    // время разворота
  int mute_q = 2;             // 0 сразу, 1 доля, 2 такт, 3 конец цикла
  int part_q = 3;             // смена парта: 0 сразу, 1 доля, 2 такт, 3 конец цикла (самого длинного лупа)
  float tempo_glide_ms = 500.0f;  // плавная смена темпа (следование темпу)
  int spd_snap = 0;               // привязка ручной скорости: 0 свободно, 1 полутоны, 2 октавы
  float spd_glide_ms = 150.0f;    // плавный ход ручной скорости
  float latency_ms = 0.0f;        // компенсация задержки аудиоинтерфейса (выход + вход), 0..100
  int count_in = 0;               // счёт перед записью основы, тактов: 0 выкл, 1, 2 (этап 8)
  int rec_thresh_db = 0;          // старт записи основы по порогу входа (только Free): 0 выкл, −60..−12 дБ
  float dub_decay = 1.0f;         // затухание старых слоёв при овердабе (Frippertronics): 0.5..1.0
};

constexpr float kMinSpeed = 0.25f, kMaxSpeed = 2.0f;  // ручная скорость дорожки, как у ленты
constexpr float kMaxPitch = 12.0f;  // сдвиг высоты дорожки, ± полутонов (этап 8)

// Микшер дорожки. Режим «Стерео»: панорама как баланс с постоянной мощностью.
// «L» и «R» (в L и R разные инструменты): дорожка играет только этот вход как моно,
// панорама ставит его: 0 — посередине, −1 — слева, +1 — справа (решение 2026-11-06).
constexpr float kMinDb = -60.0f;  // ниже — тишина (−∞)
struct Mix {
  float level_db = 0.0f;  // −60 (−∞) .. +6
  float pan = 0.0f;       // −1 .. 1
  int mode = 0;           // 0 стерео, 1 только L, 2 только R
};

// Фильтр дорожки: независимые HP, LP и BP (все три могут быть включены одновременно).
// Порядок в сигнале: HP -> LP -> BP (с Mix 0..1).
constexpr uint8_t kFltHp = 1u << 0;
constexpr uint8_t kFltLp = 1u << 1;
constexpr uint8_t kFltBp = 1u << 2;
struct TrackFilter {
  uint8_t mask = 0;       // биты: 0 HP, 1 LP, 2 BP
  float hp_hz = 20.0f;    // 20..8000 Гц
  float hp_q = 0.707f;    // 0.5..10.0
  float lp_hz = 20000.0f; // 120..20000 Гц
  float lp_q = 0.707f;    // 0.5..10.0
  float bp_hz = 1000.0f;  // 80..12000 Гц
  float bp_q = 1.5f;      // 0.5..10.0
  float bp_mix = 1.0f;    // 0..1 (1 = чистый BP, <1 = подмешивание к HP/LP)
};

// Время блока: доли считаются от начала (абсолютные), растут на beats_per_frame за кадр.
struct TimeInfo {
  double beats = 0.0;
  double beats_per_frame = 120.0 / 60.0 / 48000.0;
  int bpb = 4;
  bool rolling = false;
};

enum class TState : uint8_t { Empty, Armed, Rec, Closing, Play, Dub };

// Для выходных портов и виджета.
struct TrackView {
  uint8_t state;     // 0 пусто, 1 ждёт такта, 2 запись, 3 играет, 4 овердаб
  bool muted, mute_pending, reversed, can_undo, can_redo, stopped, locked;
  bool solo, solo_pending, fade_clearing;
  float pos;         // 0..1 доля цикла
  float speed;       // ручная скорость сейчас (с плавным ходом)
  float espeed;      // итоговая: ручная × следование темпу × автоподстройка
  float len_s;       // длина цикла, с
  uint32_t layers;   // слоёв в undo
  uint8_t count;     // счёт перед записью: долей до начала (0 — счёта нет или ждёт черты)
  float pitch;       // сдвиг высоты, полутонов (цель)
  float trim_fi;     // fade-in лупа (0..0.5)
  float trim_fo;     // fade-out лупа (0..0.5)
};

// Задание рабочему потоку: dst = src ± layer (подготовка undo/redo).
// Или (op 3) пики, (op 4) новый пул, (op 5) загрузка сессии,
// (op 6) crop (запечь trim + fades), (op 7) multiply ×2, (op 8) bake pitch.
struct WorkMsg {
  uint8_t op;  // 1 undo, 2 redo, 3 пики, 4 новый пул, 5 сессия, 6 crop, 7 multiply x2, 8 bake pitch
  uint8_t track;
  uint8_t nl;  // op 3: слоёв в lay[]
  uint8_t slot;  // op 3: место дорожки в парте (куда в общей памяти писать пики)
  int32_t src, layer, dst;
  uint64_t len;
  uint64_t lo, hi;       // op 6, 7, 8: границы [lo, hi) в src
  uint64_t src_len;      // op 6, 7, 8: полная длина src
  float fi, fo, pitch;   // op 6, 7: trim fades; op 8: pitch (полутонов)
  uint32_t gen;
  int32_t lay[kPeakLayers];
  uint32_t lno[kPeakLayers];
  MuteZone mzones[kMuteZones];  // op 6, 7: мьют-области для запекания
};
struct WorkResp {
  uint8_t op;
  uint8_t track;
  uint32_t gen;
};

class Looper {
 public:
  Looper() = default;
  ~Looper();
  Looper(const Looper&) = delete;
  Looper& operator=(const Looper&) = delete;
  // Не RT. pool_bytes — размер пула (по умолчанию 512 МБ).
  bool init(double sample_rate, size_t pool_bytes);
  bool ok() const { return pool_.ok(); }

  // RT: новый размер пула. Лупы стираются (плавно), запись не начинается, пока новый пул не готов:
  // старый пул уходит рабочему потоку, тот его освобождает и выделяет новый (не больше памяти сразу).
  void set_pool_size(size_t bytes);
  size_t pool_bytes() const { return pool_state_ == PS_IDLE ? pool_.bytes() : 0; }  // 0 — меняется
  bool pool_changing() const { return pool_state_ != PS_IDLE; }

  // RT
  void set_settings(const Settings& s) { set_ = s; }
  // Время текущего блока. Вызывать до command(), чтобы команды видели свежий транспорт.
  // Транспорт идёт: сетка = позиция Zynthian. Стоит: лупер считает доли сам по темпу.
  void set_time(const TimeInfo& t);
  const Settings& settings() const { return set_; }
  void command(Cmd c);
  void process(const float* in_l, const float* in_r, float* out_l, float* out_r, uint32_t n, const TimeInfo& t);
  bool take_work(WorkMsg& m);
  void work_done(const WorkResp& r);
  void cancel_work(const WorkMsg& m);  // хост не принял задание: вернуть всё как было
  // Память для пиков волн (общая с виджетом). nullptr — пики не считаются.
  void set_peaks(PeakShm* p) { peaks_ = p; }

  // рабочий поток
  void do_work(const WorkMsg& m, WorkResp& r);

  // RT: сетка n×n. Смена стирает все лупы (как удержание Reset, без отката);
  // микшер и ручные скорости не трогает — их сбрасывает обёртка, когда сетку сменил пользователь.
  void set_grid(int n);
  int grid() const { return ns_; }
  bool grid_pending() const { return grid_pending_ > 0; }

  // RT: состояние (view и active — по месту дорожки в текущем парте)
  int active() const { return active_; }
  int active_index() const { return idx(active_); }  // номер активной дорожки среди всех (парт × n + место)
  int part() const { return cur_part_; }
  int pending_part() const { return pend_part_; }
  bool rec_after_switch() const { return rec_after_switch_; }
  uint32_t parts_mask() const;  // бит p: в парте p что-то записано
  bool user_stopped() const { return user_stop_; }
  int playstop_pending() const { return ps_pending_; }
  double grid_beats() const { return beats_; }  // доли по сетке лупера (при стоящем транспорте — от первой записи)
  TrackView view(int i) const;
  // микшер (RT): k — дорожка 0..n×n−1; mix_epoch растёт, когда ядро меняет микшер само
  // (сброс удержанием Reset, Lock-копия) — обёртка сообщает новые значения хосту
  void set_mix(int k, const Mix& m) { mix_[k] = m; }
  void mute_slot(int slot);  // mute дорожки текущего парта (кнопка M в виджете Mixer)
  void solo_slot(int slot);  // solo дорожки текущего парта (кнопка S в виджете Mixer или педаль)
  void fade_clear_slot(int slot);  // плавное затухание и авто-очистка дорожки (откатывается Undo)
  // Касание на экране (этап 7б): те же правила, что у педалей «Следующая дорожка» и «Следующий парт».
  void select_slot(int slot);  // активной становится дорожка slot текущего парта
  void select_part(int p);     // переход в парт p по PART AT; пока ждёт границы: тот же парт или
                               // текущий — отмена, другой — новая цель
  // ручная скорость дорожки k (0..n×n−1): цель, к ней плавный ход; сброс — к 1× и в фазу с тактом
  void set_speed(int k, float s) { tr_[k].mspd = s < kMinSpeed ? kMinSpeed : (s > kMaxSpeed ? kMaxSpeed : s); }
  float speed(int k) const { return tr_[k].mspd; }
  void speed_reset(int k);
  // Сдвиг высоты дорожки k без смены темпа, полутонов (этап 8). Только у дорожки со звуком: новая
  // запись основы начинается с 0. Звук дорожки идёт в Stretch на его задержку вперёд по циклу,
  // поэтому сдвинутый звук в фазе. Овердаб на сдвинутой дорожке пишется «как слышно»: вход
  // сдвигается обратно и ложится на своё место (закрытие овердаба на эту задержку позже).
  void set_pitch(int k, float st);
  float pitch(int k) const { return tr_[k].pit; }
  // Неразрушающие границы лупа и fade in/out дорожки k (доли 0..1 и 0..0.5 от обрезанной длины).
  void set_trim(int k, float a, float b);
  void set_trim_fade(int k, float fi, float fo);
  float trim_start(int k) const { return tr_[k].trim_a; }
  float trim_end(int k) const { return tr_[k].trim_b; }
  float trim_fi(int k) const { return tr_[k].trim_fi; }
  float trim_fo(int k) const { return tr_[k].trim_fo; }
  // Неразрушающие мьют-области дорожки k (до kMuteZones интервалов [a, b] в долях 0..1).
  void set_mute_zone(int k, int z, float a, float b);
  void clear_mute_zones(int k);
  MuteZone mute_zone(int k, int z) const {
    return (k >= 0 && k < kTracks && z >= 0 && z < kMuteZones) ? tr_[k].mzones[z] : MuteZone{};
  }
  bool has_mute_zones(int k) const { return k >= 0 && k < kTracks && tr_[k].has_mzones; }
  // Операции в рабочем потоке (все откатываются Undo): запечь trim+fades, удвоить длину ×2, запечь pitch.
  bool crop_track(int k);
  bool multiply_track(int k);
  bool bake_pitch(int k);
  // Процессор не успевает: сдвиг высоты отключён (дорожки звучат без него), пока его не поменяют.
  bool pitch_overload() const { return pitch_over_; }
  int pitch_latency() const;  // задержка Stretch, кадров (0 — Stretch недоступен)
  void set_pitch_budget(float frac) { pitch_budget_ = frac; }  // доля блока на сдвиг (тесты)
  const Mix& mix(int k) const { return mix_[k]; }
  // Фильтр дорожки k (0..n×n−1): HP, LP, BP (все три независимы и могут быть включены вместе).
  void set_filter(int k, const TrackFilter& f);
  const TrackFilter& filter(int k) const { return flt_[k]; }
  void reset_filter(int k);
  void set_master_db(float db) { master_db_ = db; }
  void set_bypass(bool bypass) { bypass_ = bypass; }
  float master_db() const { return master_db_; }
  // сухой вход: всегда через уровень, панораму и режим канала активной дорожки (отдельного Dry нет,
  // решение пользователя 2026-11-08). false — вход не слышен (офлайн-тесты слушают только лупы).
  void set_monitor(bool on) { monitor_ = on; }
  void set_limiter(bool on) { lim_on_ = on; }
  bool limiter() const { return lim_on_; }
  uint32_t mix_epoch() const { return mix_epoch_; }
  float peak(int slot) const { return tpeak_[idx(slot)]; }  // пик дорожки текущего парта, 0..1+
  float master_peak(int ch) const { return mpeak_[ch & 1]; }
  float pool_fill() const;
  uint32_t free_chunks() const { return pool_.free_chunks(); }
  uint32_t total_chunks() const { return pool_.total_chunks(); }

  // ---- сессии (этап 7а, ТЗ «Сессии») ----
  // Сохранение — поток save() хоста, не RT, звук идёт:
  //   session_request_freeze(), ждать session_frozen() (обёртка ждёт с таймаутом); пока ждём, новые
  //   запись и овердаб не начинаются, начатые можно закрыть. Аудиопоток замораживает звук, когда нет
  //   записи, овердаба, взведённой записи и заданий рабочего потока. Заморожено: лупы играют,
  //   Rec, Undo, Redo, Reset молча игнорируются, смена сетки и пула ждут.
  //   session_save_audio() пишет WAV в dir, session_unfreeze() отпускает.
  void session_request_freeze() { freeze_req_.store(true, std::memory_order_release); }
  bool session_frozen() const { return frozen_.load(std::memory_order_acquire); }
  int session_save_audio(const char* dir, SessionDesc& out);  // SS_SAVED или код ошибки
  // Экспорт записанных дорожек текущего парта в dir (с trim/fade/mute-зонами/reverse).
  // Возвращает SS_EXPORTED, SS_E_EMPTY или SS_E_WRITE; manifest_out — описание для виджета/Clippy.
  int session_export_part(const char* dir, double fallback_bpm, std::string& manifest_out);
  void session_unfreeze(bool saved, uint64_t id);
  // Загрузка — restore() хоста, не RT. Описание уже проверено session_check(). Текущие лупы
  // затихают, звук читает рабочий поток (op 5), новая загрузка отменяет недочитанную. Та же сессия,
  // если звук с её сохранения или загрузки не менялся, заново не грузится.
  void session_load(const SessionDesc& d, const char* dir);
  // Для виджета и проверки (из любого потока).
  int session_status() const { return sess_status_.load(std::memory_order_relaxed); }
  void session_set_status(int s) { sess_status_.store(s, std::memory_order_relaxed); }
  float session_progress() const;
  uint32_t pool_chunks() const { return pool_chunks_.load(std::memory_order_relaxed); }
  uint64_t session_id() const { return cur_id_.load(std::memory_order_relaxed); }
  // Есть записанные лупы (или идёт запись). Из потока save(): решить, сохранять ли звук.
  bool has_loops() const { return has_content(); }
  // Есть несохранённые лупы или изменения с последнего сохранения/загрузки (потокобезопасно, из restore()).
  bool has_unsaved_loops() const { return unsaved_.load(std::memory_order_acquire); }
  // Для тестов: что играет дорожка k (все дорожки, не только текущий парт).
  const Pool& pool() const { return pool_; }
  int32_t track_sum(int k) const { return tr_[k].sum; }
  uint64_t track_len(int k) const { return tr_[k].len; }

 private:
  enum : uint8_t { U_DELTA = 1, U_SNAP = 2 };
  // смена пула: запрошена -> лупы затихают -> пул у рабочего потока -> новый подключён
  enum PoolState : uint8_t { PS_IDLE, PS_REQ, PS_DRAIN, PS_ALLOC };
  void pool_step();
  struct Entry {
    uint8_t type;
    int32_t buf;  // DELTA: слой; SNAP: сумма, на которую переключиться (-1 = пусто)
  };
  struct Track {
    TState st = TState::Empty;
    int32_t sum = -1;        // что играет (сумма всех слоёв)
    uint64_t len = 0;        // длина цикла, кадров
    // кроссфейд со старой суммы (undo, redo, reset, старт)
    int32_t xf_from = -1;
    bool xf_owned = false;   // вернуть xf_from в пул после кроссфейда
    uint32_t xf_pos = 0, xf_len = 0;
    // undo: кольцо, redo: стек
    Entry undo[kMaxUndo];
    uint32_t undo_lo = 0, undo_n = 0;
    Entry redo[kMaxUndo];
    uint32_t redo_n = 0;
    // воспроизведение
    double pos = 0.0;
    double rate = 1.0;
    int dir = 1;
    double rate_step = 0.0;
    double xpos = 0.0;       // позиция чтения xf_from (при перескоке фазы отличается от pos)
    // фаза относительно сетки (Quantize): позиция 0 цикла приходится на долю b0 + k*loop_beats
    bool synced = false;
    bool rec_q = false;
    double b0 = 0.0, loop_beats = 0.0, rec_bpf = 0.0;
    // скорость: ручная цель, ручная сейчас (плавный ход), итоговая на этот блок
    float mspd = 1.0f;
    double mcur = 1.0;
    double spd = 1.0;
    double tspd = 1.0;         // следование темпу (с подстройкой фазы), без ручной
    bool phase_reset = false;  // сброс скорости: когда дойдёт до 1×, встать в фазу с тактом
    bool phase_wait = false;   // ждём границы (MUTE AT)
    // овердаб с пересчётом под скорость: прошлая позиция головки и прошлый вход
    double wprev = 0.0;
    float wl_prev = 0.0f, wr_prev = 0.0f;
    bool wfirst = true;
    int64_t rev_wait = -1;   // Quantize: кадров до начала разворота (-1 = не ждём)
    double rev_n = 0.0;      // длина разворота, кадров
    // запись основы
    int32_t rec = -1;
    uint64_t rec_frames = 0, rec_target = 0;
    bool rec_no_dub = false;
    // компенсация задержки: запись с черты начинается на столько кадров позже (вход опаздывает)
    uint32_t rec_wait = 0;    // Armed: кадров до начала записи после черты
    uint8_t count_n = 0;      // Armed: тактов счёта перед записью (взято из настроек при нажатии)
    double count_end = -1.0;  // Armed: доля, на которой счёт кончается (-1 — счёт ещё не начался)
    uint32_t rec_lat = 0;     // запись начата с задержкой: на столько позиция после закрытия цикла дальше  // ROP: ушли на другую дорожку во время записи — после закрытия цикла без овердаба
    // волна записи: кадров в колонке, кадров в текущей колонке, её минимум и максимум
    uint64_t rpk_step = 0, rpk_n = 0;
    float rpk_mn = 0.0f, rpk_mx = 0.0f;
    // стык цикла и овердаб
    uint64_t seam_t = 0;     // кадров после закрытия цикла; < xf — пишется хвост
    int32_t layer = -1;
    uint64_t dub_t = 0;      // кадров с начала овердаба
    int64_t dub_end = -1;    // >= 0: идёт затухание конца овердаба
    bool undo_after_dub = false;
    bool reset_after_dub = false;
    // mute, solo, fade-to-clear
    bool muted = false, mute_pending = false;
    bool solo = false, solo_pending = false;
    bool fade_clear = false;
    bool stopped = false;    // транспорт Zynthian остановлен: дорожка затихла и ждёт пуска
    bool ustop = false;      // остановлена педалью Play/Stop: ждёт повторного нажатия
    float sgain = 1.0f;      // огибающая остановки по транспорту
    float gain = 1.0f;
    bool busy = false;       // рабочий поток считает undo/redo этой дорожки
    int8_t undo_q = 0;       // очередь быстрых нажатий undo (<0) / redo (>0)
    // антиалиасинг-фильтр для овердаба на замедленной скорости
    float dub_lpf_l = 0.0f, dub_lpf_r = 0.0f;
    // пики для волн: поколение суммы, нужен пересчёт, пересчёт идёт, аудиопоток дорисовал
    uint32_t pgen = 0;
    bool pdirty = false, pinflight = false, plive = false;
    // Lock: пойдёт в следующий пустой парт; lock_to — копия ждёт конца овердаба
    bool locked = false;
    int lock_to = -1;
    bool lock_ready = false;  // овердаб затух: копия делается в начале следующего кадра
    // сдвиг высоты (этап 8): цель и сейчас (плавный ход), доля сдвинутого звука в выходе
    float pit = 0.0f;
    double pcur = 0.0;
    float pw = 0.0f;
    int8_t eng = -1;          // Stretch воспроизведения (номер в банке), -1 — нет
    double apos = 0.0;        // позиция чтения для Stretch: на его задержку впереди
    double axpos = 0.0;       // то же для старой суммы, пока идёт кроссфейд undo/redo
    float ag = 1.0f;          // кроссфейд старой суммы в Stretch (1 — только новая)
    bool axf = false;
    int8_t deng = -1;         // Stretch овердаба (вход сдвигается обратно), -1 — нет
    uint32_t dlat = 0;        // его задержка, кадров
    bool ddrain = false;      // овердаб закрыт: дописываем то, что ещё в Stretch
    uint32_t ddrain_n = 0;
    float dgate = 1.0f;       // вход в Stretch овердаба (после закрытия плавно в 0)
    // неразрушающие границы цикла (доли 0..1 от len) и fade-in / fade-out (0..0.5 от обрезанной длины)
    float trim_a = 0.0f;
    float trim_b = 1.0f;
    float trim_fi = 0.0f;
    float trim_fo = 0.0f;
    MuteZone mzones[kMuteZones];
    bool has_mzones = false;
    float mz_gain = 1.0f;     // плавный коэффициент мьют-областей (5 мс кроссфейд, без щелчков)
  };

  // команды
  void rec_press(int ti);
  void undo(int ti);
  void redo(int ti);
  void reset_track(int ti);
  void reset_all_now(bool full = true);  // full: и микшер со скоростями
  void apply_grid();
  void start_rec(int ti);
  void prefill_rec(int ti);  // старт по порогу: в начало записи — вход за 10 мс до атаки
  void rec_on_boundary(int ti);  // запись с черты (такт, переход парта) с учётом компенсации задержки
  void cancel_rec(int ti);
  void close_loop(int ti, uint64_t L);
  void request_close(int ti);
  void start_dub(int ti);
  void end_dub(int ti);
  void end_dub_now(int ti);  // без дописывания хвоста Stretch (кончилась память)
  void finish_dub(int ti);
  void apply_mute(int ti);
  void apply_solo(int ti);
  void update_part_solo();
  void drain_undo_queue();
  void start_reverse(Track& t, double n);
  void resync(int ti);
  void mark_peaks(Track& t) {
    ++t.pgen;
    t.pdirty = true;
  }
  void live_peaks(int ti, uint64_t p);
  void rec_peaks_start(int ti);
  void rec_peaks(int ti, float l, float r);
  void transport_stop();
  void transport_start();
  void wake(int ti);
  void apply_playstop(bool stop);
  void leave_track(int ti);
  void request_part(int target);  // переход по PART AT (переход ещё не ждёт границы)
  // парты
  int idx(int slot) const { return cur_part_ * ns_ + slot; }
  bool in_cur(int k) const { return k / ns_ == cur_part_; }
  int slot_of(int k) const { return k % ns_; }
  bool part_has_content(int p) const;
  void switch_part(int p);
  void clone_into(int from, int to);
  void clear_track(int k);
  void default_locks();

  // undo/redo и память
  void push_undo(Track& t, Entry e);
  void clear_redo(Track& t);
  void free_buf_safe(Track& t, int32_t b);
  void drop_entry_bufs(Track& t, const Entry& e);
  bool reserve(uint32_t need, int prefer);
  void swap_to(int ti, int32_t new_sum, bool free_old);
  bool post_job(int ti, uint8_t op, int32_t layer);

  // звук
  void track_sample(int ti, uint32_t i, float il, float ir, float& ol, float& orr);
  void reset_mixer();
  static void mix_matrix(const Mix& m, float out[4]);
  void read_sum(const Track& t, int32_t b, double pos, float& l, float& r) const;
  void read_loop(const Track& t, int32_t b, double pos, float& l, float& r) const;
  void read_loop_ex(int32_t b, uint64_t len, uint64_t lo, uint64_t hi, float fi, float fo, double pos, float& l,
                    float& r) const;
  void trim_bounds(const Track& t, uint64_t& lo, uint64_t& hi) const;
  void write_add(int32_t b, uint64_t p, float l, float r);
  void seam_write(Track& t, float l, float r);
  void dub_write(int ti, uint64_t p, float l, float r);
  float dub_env(Track& t);
  bool dub_put(int ti, uint64_t p, float l, float r, float env);
  void dub_resampled(int ti, float il, float ir, double step);
  double dub_pos(const Track& t, double step, uint32_t extra) const;
  void update_speeds(uint32_t n);
  // сдвиг высоты
  struct PitchBank;
  static constexpr int kPitchEng = 12, kDubEng = 2;
  static constexpr uint32_t kPitchBlock = 4096;  // блок больше — сдвиг на этот блок выключен
  void pitch_block(const float* in_l, const float* in_r, uint32_t n);
  void pitch_release(Track& t);
  void dub_release(Track& t);
  void pitch_fill(Track& t, float* l, float* r, uint32_t n, double from, double step);
  float snap_speed(float s) const;
  void on_grid(bool beat, bool bar);
  bool has_content() const;
  uint64_t bar_frames() const;

  Pool pool_;
  Pool spare_;               // смена пула: сюда уходит старый, здесь рабочий поток выделяет новый
  PoolState pool_state_ = PS_IDLE;
  size_t pool_req_ = 0;
  bool pool_msg_ = false;    // задание op 4 ещё не отдано рабочему потоку
  Settings set_;
  double sr_ = 48000.0;
  uint32_t xf_ = 480;          // внутренний кроссфейд стыка, овердаба, undo (10 мс)
  // вход за последние кадры (старт записи по порогу берёт из него 10 мс до атаки)
  static constexpr uint32_t kPreMax = 2048;
  float pre_l_[kPreMax] = {}, pre_r_[kPreMax] = {};
  uint32_t pre_w_ = 0, pre_n_ = 0;
  Track tr_[kTracks];
  int active_ = 0;
  int ns_ = 4;              // сетка: партов и дорожек в парте
  uint32_t lat_ = 0;        // компенсация задержки, кадров (из настройки, на этот блок)
  bool rec_waiting_ = false;  // какая-то дорожка ждёт начала записи после черты
  int grid_pending_ = -1;   // смена сетки ждёт конца задания рабочего потока
  // сетка
  double beats_ = 0.0, bpf_ = 0.0;  // сетка: при стоящем транспорте лупер считает сам
  int bpb_ = 4;
  bool rolling_ = false;
  bool time_seen_ = false;
  bool user_stop_ = false;  // лупы остановлены педалью Play/Stop
  bool tstop_ = false;      // лупы затихли из-за остановки транспорта
  bool hold_ = false;       // транспорт стоит, всё затихло и ждать нечего: счёт тактов и курсоры в 0
  int cur_part_ = 0;
  int pend_part_ = -1;      // парт, ждущий границы (-1 нет)
  bool part_solo_ = false;  // в текущем парте есть хотя бы одна дорожка с Solo
  bool clones_pending_ = false;
  bool rec_after_switch_ = false;
  bool part_due_ = false;     // конец цикла: переход в начале следующего кадра
  int master_ = -1;           // самая длинная играющая дорожка текущего парта (её цикл — «конец цикла»)  // Rec нажат, пока переход ждёт: запись в новом парте на границе
  int ps_pending_ = 0;      // ждёт границы: 1 — стоп, 2 — старт
  // рабочий поток: одно задание за раз
  bool job_pending_ = false, job_running_ = false;
  WorkMsg job_{};
  bool reset_all_pending_ = false;
  PeakShm* peaks_ = nullptr;
  // микшер: целевые значения, коэффициенты LL RL LR RR в начале блока и шаг за кадр
  Mix mix_[kTracks];
  // фильтр дорожки: Cytomic TPT SVF 12 дБ/окт (HP -> LP -> BP с Mix), плавный байпас и сглаживание
  struct SvfBand {
    float ic1[2] = {};
    float ic2[2] = {};
    float wet = 0.0f;
    float g = 0.0f, tg = 0.0f;
    float k = 1.4142136f, tk = 1.4142136f;
    float mix = 1.0f;
    bool init = false;
  };
  struct FilterState {
    SvfBand hp, lp, bp;
  };
  TrackFilter flt_[kTracks];
  FilterState fstate_[kTracks];
  void filter_update_targets(int k);
  void filter_sample(int k, float& l, float& r);
  float mcur_[kTracks][4] = {};
  float mstep_[kTracks][4] = {};
  float bmax_[kTracks] = {};
  float tpeak_[kTracks] = {};
  float master_db_ = 0.0f;
  float master_g_ = 1.0f;
  bool bypass_ = false, bypass_ready_ = false;
  float bypass_mix_ = 0.0f;
  bool monitor_ = true;
  float dcur_[4] = {}, dstep_[4] = {};  // сухой вход: матрица активной дорожки, сглаженная
  bool lim_on_ = true;
  float lim_env_ = 0.0f;
  float mpeak_[2] = {};
  uint32_t mix_epoch_ = 0;
  PitchBank* pb_ = nullptr;
  bool pblock_ = false;        // в этом блоке сдвиг считается
  uint32_t oseek_gap_ = 1u << 20;  // кадров с последнего запуска Stretch (не чаще раза в 256 кадров)
  float pitch_budget_ = 0.5f;  // доля блока: дольше в среднем — перегрузка
  double pitch_load_ = 0.0;
  bool pitch_over_ = false;
  uint32_t last_n_ = 128;      // размер прошлого блока

  // ---- сессии ----
  void session_step();            // RT, в начале блока: заморозка и шаги загрузки
  bool can_freeze() const;
  bool rec_blocked() const {      // новые запись и овердаб не начинаются: Save ждёт или идёт
    return freeze_req_.load(std::memory_order_relaxed) || frozen_.load(std::memory_order_relaxed);
  }
  void install_session(const SessionDesc& d);
  void session_enter(double e);   // загруженная сессия вступает: на такте или при пуске транспорта
  void session_rebase(double e);
  bool silent_for_swap() const;   // всё затихло и рабочий поток пул не читает
  void update_unsaved();          // обновить unsaved_ (RT)
  std::atomic<uint64_t> edit_epoch_{0};  // растёт при каждом изменении записанного звука (RT)
  std::atomic<bool> unsaved_{false};     // есть несохранённые лупы (читает restore())
  // заморозка: запрос от потока save(), ответ аудиопотока
  std::atomic<bool> freeze_req_{false};
  std::atomic<bool> frozen_{false};
  SessionDesc frozen_desc_;       // снимок на момент заморозки (пишет RT до frozen_)
  float frozen_mix_[kMaxSlots][4] = {};
  bool frozen_solo_[kMaxSlots] = {};
  bool frozen_part_solo_ = false;
  float frozen_master_ = 1.0f;
  uint64_t frozen_epoch_ = 0;
  std::atomic<uint64_t> saved_epoch_{~0ull};  // edit_epoch_ при сохранении или загрузке cur_id_
  std::atomic<uint64_t> cur_id_{0};           // сессия, которая сейчас в лупере (0 — никакая)
  std::atomic<int> sess_status_{SS_IDLE};
  std::atomic<uint64_t> sess_done_{0}, sess_total_{0};  // кадров записано или прочитано из всех
  std::atomic<uint32_t> pool_chunks_{0};
  // загрузка: запрос (только не-RT потоки, под мьютексом), номер запроса — атомарно для RT
  std::mutex load_mx_;
  SessionDesc load_desc_;
  std::string load_dir_;
  uint32_t load_slot_gen_ = 0;
  std::atomic<uint32_t> load_gen_{0};
  std::atomic<uint64_t> load_id_{0};
  enum LoadState : uint8_t { LS_IDLE, LS_REQ, LS_DRAIN, LS_LOADING };
  LoadState load_state_ = LS_IDLE;
  uint32_t load_seen_ = 0;        // последний запрос, который аудиопоток принял
  bool load_msg_ = false;         // задание op 5 ещё не отдано рабочему потоку
  struct LoadResult {
    uint32_t gen = 0;
    int status = SS_IDLE;
    SessionDesc desc;
  } load_res_;                    // пишет рабочий поток, читает work_done (после ответа)
  bool entry_pending_ = false;    // загружено при идущем транспорте: вступить на ближайшем такте
  bool rebase_pending_ = false;   // загружено при стоящем: фаза — от пуска транспорта
};

}  // namespace alp
