# boot_loader_rx72n_envision_kit

The HardwareDebug pre-build step runs [boot_version.py](e2studio_ccrx/boot_version.py)
with Python 3 and Git. It writes the core commit and a UTC build ID to
`HardwareDebug/boot_version.h`. The ID includes the consumer commit and
`.dirty` for a modified checkout. When building a temporary project, pass the
consumer checkout as the script's argument. An exported tree without Git
metadata reports `unknown` for the core or just the timestamp for the build.
Read the `Bootloader:` line on startup or use the
[ROM record](e2studio_ccrx/lib/rx_bootloader/docs/architecture.md#版の記録).

The pinned bootloader supports `RX_BOOTLOADER_REQUIRE_NEWER_RELEASE=1` for
products that always start with a signed VALID factory image and a positive
release number. This project leaves it disabled so that standalone UART
installation on a blank board remains available. See the [bootloader
configuration](e2studio_ccrx/lib/rx_bootloader/README.md).

Legacy RX72N Envision Kit bootloader project imported from:
- `rx72n-envision-kit/projects/renesas/rx72n_envision_kit/e2studio/boot_loader`

Current intent:
- keep the folder name `boot_loader_rx72n_envision_kit` inside `iot-reference-rx`
- use the legacy `rx72n_boot_loader` implementation for initial image download and reset handoff
- keep the latest FreeRTOS app track in `Projects/aws_ether_rx72n_envision_kit`

Notes:
- the e2studio metadata is aligned so the imported project builds as `boot_loader_rx72n_envision_kit`
- RSU generation for local bring-up now uses the app-side PRM CSV because the legacy bootloader does not carry the `r_fwup` sample tool tree
- MCUboot remains out of scope for this issue

## Flash layout

The bootloader occupies the final 64 KiB of each bank: 0xFFFF0000–0xFFFFFFFF in bank 0 and 0xFFDF0000 at the start of its bank 1 copy. The application exception and reset vectors are 0xFFFEFF80 and 0xFFFEFFFC.
