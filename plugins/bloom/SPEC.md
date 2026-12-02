# Eka Bloom widget rendering contract

This step changes rendering and touch/resource cleanup. Preserve LV2 URI, symbols,
ports, DSP, presets, note history and existing transport behavior.

- The host drives drawing and monitor refreshes. Retain all four views' Canvas items
  until size/view changes. Hide unused topology variants and keep caches bounded.
  Cache complete unchanged frames; write changed coordinates/options only.
- Preserve five lane editors, interpolated swipes, polyrhythm, ratchets/drift, roll
  history/window, Scale keyboard/degrees, Latch, performance pads and XY.
- Release owned pads/XY on hide/unmap/processor change/destroy. Preserve external
  changes to FX/Density/Dynamics. Ignore hidden touch callbacks.
- Close old memory mappings when changing processor or destroying the widget;
  cancel the transport timer on destroy and reject late timer callbacks.

Remaining conformance work: the existing `/dev/shm` note ring and UI-to-plugin zynseq
beat feedback remain. The 33 ms transport timer deliberately continues while hidden:
removing it would change stopping/restarting scenes while JACK stays rolling and
Latch cleanup. This is separate from drawing and still violates strict widget-only
LV2 monitor/control data flow and no-own-polling rules. A follow-up must agree on an
LV2 transport/history protocol and ensure musical behavior is independent of the UI.

Validation: `python3 tools/check-bloom-widget.py`, also run by `make test` and CI on
ARM64/x86_64. Uses an in-memory copy of the real Viz format, with no `/dev/shm` files;
covers four views/sizes, gestures, idle/moving data, ownership and transport cleanup.
