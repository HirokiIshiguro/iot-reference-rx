# Application LittleFS integration

`lfs_common_data.c` uses the public API of the pristine `rm_littlefs_rx` submodule.
The application and bootloader build the same upstream littlefs core. The selected
source revisions are recorded in the product dependency manifest and gitlinks.
The old RA/FSP-derived `RM_LITTLEFS_FLASH_*` adapter and shim headers are removed.

The application partition comes from each project's `rm_littlefs_flash_config.h`;
the RX adapter settings come from `rm_littlefs_rx_config.h`. The bootloader uses its
public `rx_bootloader_config.h`. The product tests compile those actual headers
and check that all seven applications and the three bootloaders use the full data flash,
with the same base address and read/program/block/cache geometry. The Smart Configurator
settings define the application block count and the adapter block size.

| MCU | Data flash | Blocks per new filesystem |
|---|---:|---:|
| RX65N | 32 KiB | 256 × 128 B |
| RX72N | 32 KiB | 256 × 128 B |
| RX671 | 8 KiB | 64 × 128 B |

Initialize storage with `littlFs_init()` during startup before other storage users
run. Repeated successful initialization preserves the mounted filesystem. As in
the previous application integration, the application enables formatting when a
filesystem cannot be mounted. If the mount returns `LFS_ERR_INVAL`, the adapter retries
with the on-flash block count without formatting. On RX65N and RX72N the existing
16 KiB filesystem retains its capacity and contents. A new format uses 32 KiB.
Application OTA leaves the installed bootloader in place. On RX65N and RX72N, update
the bootloader before formatting a device that might still run the old bootloader.

| Bootloader | Filesystem on flash | Result |
|---|---:|---|
| Old 16 KiB | 16 KiB | Can read the signer key |
| Old 16 KiB | 32 KiB | Rejects the filesystem and cannot read the signer key |
| Updated 32 KiB | 16 KiB | Can read the signer key and preserves the 16 KiB filesystem |
| Updated 32 KiB | 32 KiB | Can read the signer key |

Keep the 16 KiB filesystem when updating only the application on a device with the
old bootloader. The updated adapter mounts it at its existing capacity. Formatting a
blank volume or explicitly formatting it from the updated application creates a 32 KiB
filesystem. The updated bootloader can read either geometry when the signer key is present.

All product CLI, KVS, PKCS11, TSIP and stdio calls use `LfsCommon_*` functions. A
single static FreeRTOS mutex serializes each complete public filesystem operation,
including the adapter's synchronous BGO completion wait. Explicit formatting uses
`RM_LITTLEFS_Format()` while holding the same mutex. Borrowed littlefs and the RX
adapter are built without `LFS_THREADSAFE`: the adapter does not install the lock
callbacks required by that option. No borrowed source or callback is replaced.

The existing application Flash service installs the BGO callback shared with OTA.
`RM_RTOS_ABSTRACTION_SetSleepTask()` binds the adapter's public busy-wait hook to
one FreeRTOS tick when the scheduler runs. The adapter remains responsible for the
Flash block callbacks and completion polling.

`tools/ci/tests/test_product_littlefs.py` exercises the actual application headers,
the pristine RX API, and a pristine littlefs filesystem backed by host RAM. It
checks storage errors, mutex release, retries, idempotent initialization, and a public
signer file roundtrip. It runs the actual RX adapter against the app and bootloader
configurations to verify the 16 KiB filesystem survives a 32 KiB configuration
and that an erased region formats to 256 blocks. Host tests and object compilation do not
establish device execution or OTA compatibility.
