# ztiot-vlsi:v9-r3 = ztiot-vlsi:v9 (iverilog 12, cocotb, sv2v, yosys, sby, yices) + the
# pinned host crypto the R3 benches use to build/verify CMAC'd frames (same pin as the
# R1/R2 container image). Build:  docker build -t ztiot-vlsi:v9-r3 vlsi/r3/tb
FROM ztiot-vlsi:v9
RUN pip install --no-cache-dir cryptography==43.0.3 pyyaml==6.0.2 loguru==0.7.2
