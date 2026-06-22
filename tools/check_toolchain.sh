#!/usr/bin/env bash
# VLSI Toolchain Detection Script
# Run INSIDE Docker: docker run --rm -v "$(pwd):/work" -w /work ztiot-vlsi:v0 bash tools/check_toolchain.sh
# Or from host (shows what's in PATH on host):  bash tools/check_toolchain.sh

PASS="[PASS]"
FAIL="[MISSING]"
WARN="[WARN]"

check_tool() {
    local tool=$1
    local tier=$2
    local purpose=$3
    if command -v "$tool" &>/dev/null; then
        local ver
        ver=$("$tool" --version 2>&1 | head -1) || ver=$("$tool" -version 2>&1 | head -1) || ver="(version unknown)"
        printf "%s %-8s %-30s %s\n" "$PASS" "$tier" "$tool" "$ver"
    else
        if [ "$tier" = "TIER1" ]; then
            printf "%s %-8s %-30s MISSING — required for FPGA flow\n" "$FAIL" "$tier" "$tool"
        else
            printf "%s %-8s %-30s not found (optional)\n" "$WARN" "$tier" "$tool"
        fi
    fi
}

check_python_pkg() {
    local pkg=$1
    local tier=$2
    if python3 -c "import $pkg; print('$PASS', '$tier', '$pkg', getattr($pkg, '__version__', 'installed'))" 2>/dev/null; then
        return
    fi
    if [ "$tier" = "TIER1" ]; then
        printf "%s %-8s %s MISSING — pip install %s\n" "$FAIL" "$tier" "$pkg" "$pkg"
    else
        printf "%s %-8s %s not installed (optional)\n" "$WARN" "$tier" "$pkg"
    fi
}

echo "========================================================"
echo " VLSI Toolchain Check — Hardware Zero-Trust IoT Security SoC"
echo " $(date -u)"
echo "========================================================"
echo ""
echo "--- TIER 1 (Required for full FPGA flow) ---"
check_tool vivado                 TIER1  "FPGA synthesis/implementation (Vivado batch)"
check_tool verilator              TIER1  "RTL simulation (cocotb backend)"
check_tool gtkwave                TIER1  "Waveform viewer"
check_python_pkg cocotb           TIER1

echo ""
echo "--- TIER 2 (Recommended for patent-grade rigor) ---"
check_tool yosys                  TIER2  "Open synthesis / formal prep"
check_tool sby                    TIER2  "Formal verification (SymbiYosys)"
check_tool verible-verilog-lint   TIER2  "RTL lint (style + semantic)"
check_tool iverilog               TIER2  "Alternative RTL simulator"
check_python_pkg scipy            TIER2
check_python_pkg numpy            TIER2

echo ""
echo "========================================================"
echo " To run inside Docker:"
echo "   docker run --rm -v \"\$(pwd):/work\" -w /work ztiot-vlsi:v0 bash tools/check_toolchain.sh"
echo "========================================================"
