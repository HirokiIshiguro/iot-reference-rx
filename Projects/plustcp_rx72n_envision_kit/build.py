"""Build the stand-alone DHCP test with CC-RX 3.07 from the two pinned FreeRTOS submodules."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
sys.dont_write_bytecode = True
from timing_build import instrument

app = Path(__file__).resolve().parent
root = app.parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("output", type=Path)
parser.add_argument("--network-interface", type=Path, help="RX NetworkInterface.c from a separate checkout")
args = parser.parse_args()
out = args.output.resolve()
override = args.network_interface.resolve() if args.network_interface else None
if override and (override.name != "NetworkInterface.c" or not override.is_file()):
    parser.error("expected the path to RX/NetworkInterface.c")
out.mkdir(parents=True, exist_ok=True)
os.chdir(root)
bin_dir = Path(os.environ.get("CCRX_BIN", r"C:\Program Files (x86)\Renesas\RX\3_7_0\bin"))
os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ["PATH"]
os.environ["INC_RX"] = str(bin_dir.parent / "include")
os.environ["BIN_RX"] = str(bin_dir)
os.environ["TMP_RX"] = str(out)
src = Path("Projects/aws_ether_rx72n_envision_kit_tsip/e2studio_ccrx/src")
fit = src / "smc_gen"
kernel = Path("Middleware/FreeRTOS/FreeRTOS-Kernel")
port = kernel / "portable/Renesas/RX700v3_DPFPU"
tcp = Path("Middleware/FreeRTOS/FreeRTOS-Plus-TCP/source")
rx = tcp / "portable/NetworkInterface/RX"
includes = [app.relative_to(root), src / "board_config", src / "frtos_config", src / "frtos_startup",
            kernel / "include", port, tcp / "include", tcp / "portable/Compiler/Renesas",
            "Demos/cli", "Middleware/logging/include", "Common/FreeRTOS_common/compiler_support/ccrx",
            fit, fit / "r_sci_rx/src", fit / "r_byteq/src"]
modules = ["r_bsp", "r_config", "general", "r_pincfg", "r_byteq", "r_sci_rx", "r_ether_rx"]
includes.extend(fit / name for name in modules)
sources = [app.relative_to(root) / "timing.c", app.relative_to(root) / "main.c", src / "application_code/freertos_heap.c",
           src / "frtos_startup/freertos_start.c", src / "frtos_startup/freertos_object_init.c",
           Path("Common/FreeRTOS_common/network_support/onchip_rx_ether/freertos_ip_hook.c"),
           Path("Demos/cli/serial.c"), Path("Middleware/logging/iot_logging_task_dynamic_buffers.c"),
           port / "port.c", port / "port_asm.src", kernel / "portable/MemMang/heap_5.c",
           tcp / "portable/BufferManagement/BufferAllocation_2.c", override or rx / "NetworkInterface.c",
           rx / "ether_callback.c"]
sources.extend(kernel / (name + ".c") for name in ("tasks", "queue", "list", "timers", "event_groups", "stream_buffer"))
sources.extend(sorted(tcp.glob("*.c")))
for name in ("general", "r_bsp", "r_byteq/src", "r_sci_rx/src", "r_ether_rx/src"):
    sources.extend(sorted((fit / name).rglob("*.c")))
sources.extend(fit / "r_pincfg" / name for name in ("Pin.c", "r_ether_rx_pinset.c", "r_sci_rx_pinset.c"))


def run(*args):
    print(subprocess.list2cmdline(args), flush=True)
    subprocess.run(args, check=True)


cpu = ["-isa=rxv3", "-fpu", "-dpfpu"]
objects = []
for source in sources:
    obj = out / (source.stem + ".obj")
    assert source.is_file() and obj not in objects, source
    objects.append(obj)
    original = source
    source = instrument(original, out)
    opts = ["-include=" + str(original.parent), "-lang=c99", "-utf8", "-asmopt=-bank", "-goptimize", "-tfu=intrinsic", "-outcode=utf8",
            "-define=__LITTLE_ENDIAN__,CONFIG_FREERTOS_ASSERT_FAIL_ABORT,CONFIG_USE_PERCEPIO_TRACE_RECORDER=0",
            *("-include=" + str(path) for path in includes)]
    if source.suffix == ".src":
        run("asrx", *cpu, "-utf8", "-bank", "-goptimize", "-output=" + str(obj), str(source))
    else:
        run("ccrx", *cpu, *opts, "-output=obj=" + str(obj), str(source))

os.chdir(out)
run("lbgrx", *cpu, "-lang=c99", "-head=runtime,stdio,stdlib,string,ctype,math,stdarg", "-goptimize", "-output=runtime.lib")
# Preserve both heap regions and Ethernet RAM placement. Boot directly from the RX reset vector.
layout = ("SU,SI,R_1,B_2,R,B_FREERTOS_HEAP*/04,"
          "B_ETHERNET_BUFFERS*,B_RX_DESC*,B_TX_DESC*,B,B_1,R_2,B_8,R_8,"
          "BEXRAM_1,REXRAM_1,BEXRAM_2,REXRAM_2,BEXRAM,REXRAM,BEXRAM_8,REXRAM_8,B_MULTI_TLS_HEAP*/0800000,"
          "PResetPRG,C_1,C_2,C,C_8,C$*,D*,W*,L,P/0FFE00300,EXCEPTVECT/0FFFFFF80,RESETVECT/0FFFFFFFC")
rom = "DEXRAM=REXRAM,DEXRAM_2=REXRAM_2,D=R,D_8=R_8,DEXRAM_8=REXRAM_8,D_1=R_1,D_2=R_2,DEXRAM_1=REXRAM_1"
run("rlink", "-form=absolute", "-output=dhcp.abs", "-start=" + layout, "-rom=" + rom,
    "-vect=_undefined_interrupt_source_isr", "-noprelink", "-samesize=1E",
    "-samecode_forbid=_xPortStartScheduler,_vSoftwareInterruptISR,_vTickISR", "-list=dhcp.map", "-show=all",
    "-library=runtime.lib", *(obj.name for obj in objects))
run("rlink", "-form=stype", "-output=dhcp.mot", "-byte_count=10", "dhcp.abs")
