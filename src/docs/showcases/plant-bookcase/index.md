# Plant bookcase

Use simulated soil readings and recorded shelf status to build a morning report for a plant bookcase.

**Build log · In progress · Read-only · Scripted · Pico + Jetson**

The gateway keeps a soil reading and its calibration together. In the simulator, disconnecting the reference probe produces a fault. Reconnecting restores the reading. A client that was offline can retrieve both changes by cursor.

Run the [bookcase example](../../../examples/plant-bookcase/README.md) to read scripted lamp and printer status and exercise the watch. For a smaller starting point, [catch an unplugged soil probe](../../recipes/soil-unplug.md).

[Gateway setup and morning report](gateway-watch.md) · [Pico pin worksheet](photographed-pins.md) · [LED bench procedure](dry-led-bench.md) · [All pages](../../llms.txt)
