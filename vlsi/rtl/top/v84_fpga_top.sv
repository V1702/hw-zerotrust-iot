// =====================================================================
// v84_fpga_top.sv — Phase V8.4 board-level wrapper for the Nexys A7-100T.
//
// PURPOSE (patent evidence — real silicon SCA measurement):
//   Demonstrates that the on-chip power_proxy_sensor (SIM_MODE=0, real
//   ring-oscillator edge counter) detects AES side-channel leakage on real
//   Artix-7 silicon, and that input masking suppresses it.
//
// DESIGN DECISION: one aes256_core (iterative), ~10K LUTs, fits xc7a100t.
//   aes256_masked with SECURE_SBOX=1 fully unrolls 256 table entries per
//   S-box byte (~173K LUTs — exceeds the 63K LUT budget).  Instead, two
//   campaign phases demonstrate the same TVLA principle:
//
//   Phase 0 — "unprotected":
//     PT is used directly.  Fixed-PT encryptions produce a reproducible
//     power signature; random-PT encryptions do not.  TVLA expects |t| >> 4.5.
//
//   Phase 1 — "plaintext-masked":
//     PT is XOR-ed with a fresh random mask (mask_lfsr) before every
//     encryption, so even fixed-PT encryptions have a random AES input.
//     The on-chip RO sensor sees random, uncorrelated power → |t| < 4.5.
//     This demonstrates the monitor's discrimination capability: it can
//     distinguish whether the plaintext-to-power correlation is present.
//
// The aes256_masked (SECURE_SBOX=1) countermeasure evidence is provided by
// V8.2 RTL simulation (TVLA 1.58 on real Verilator traces); V8.4 real-board
// confirms the sensor sensitivity and the plaintext-masking detection.
//
// UART FRAME (7 bytes, 115200-8N1):
//   0: 0xA5  — SOF
//   1: {7'b0, phase_sel}  — 0=unprotected  1=pt-masked
//   2: {7'b0, group}      — 0=fixed-PT     1=random-PT
//   3: power_proxy_sample[15:8]
//   4: power_proxy_sample[7:0]
//   5: ct_xor             — XOR of 16 ciphertext bytes (proves AES ran)
//   6: 0x5A  — EOF
//
// BOARD CONNECTIONS (Nexys A7-100T):
//   clk_100m  — E3   (100 MHz oscillator)
//   btn_rstn  — C12  (CPU_RESETN, active-low)
//   btn_start — M18  (BTNU, active-high)
//   uart_txd  — D4   (FPGA→PC RXD_OUT)
//   led[0]    — H17  (campaign running)
//   led[1]    — K15  (pt-masked phase active)
//   led[2]    — J13  (campaign complete)
//   led[3]    — N14  (spare)
// =====================================================================
`timescale 1ns/1ps
`include "security_pkg.sv"

module v84_fpga_top
  import security_pkg::*;
(
  input  logic       clk_100m,
  input  logic       btn_rstn,    // CPU_RESETN, active-low
  input  logic       btn_start,   // BTNU, active-high
  output logic       uart_txd,
  output logic [3:0] led
);

  // ── 100 MHz → 25 MHz via counter toggle + BUFG ───────────────────────
  logic [1:0] div_cnt;
  always_ff @(posedge clk_100m or negedge btn_rstn) begin
    if (!btn_rstn) div_cnt <= 2'd0;
    else           div_cnt <= div_cnt + 2'd1;
  end
  logic clk_25m;
  BUFG u_bufg (.I(div_cnt[1]), .O(clk_25m));

  // ── 2-FF reset synchroniser to clk_25m ───────────────────────────────
  logic rst_s1, rst_n;
  always_ff @(posedge clk_25m or negedge btn_rstn) begin
    if (!btn_rstn) {rst_n, rst_s1} <= 2'b00;
    else           {rst_n, rst_s1} <= {rst_s1, 1'b1};
  end

  // ── Campaign parameters ───────────────────────────────────────────────
  // 512+512 per phase -> 1024/phase x 2 phases = 2048 total ILA strobes,
  // exactly filling the depth-2048 ILA so the JTAG capture completes cleanly.
  localparam int unsigned N_FIXED  = 512;
  localparam int unsigned N_RANDOM = 512;
  localparam int unsigned N_ENC    = N_FIXED + N_RANDOM;   // 1024 per phase

  localparam logic [AES_KEY_WIDTH-1:0]   AES_KEY  =
    256'h000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f;
  localparam logic [AES_BLOCK_WIDTH-1:0] PT_FIXED =
    128'h00112233445566778899aabbccddeeff;

  // ── LFSR A: random plaintexts (128-bit Fibonacci) ─────────────────────
  logic [127:0] lfsr_pt;
  logic         lfsr_pt_adv;
  wire          lfsr_pt_fb = lfsr_pt[127] ^ lfsr_pt[125] ^ lfsr_pt[100] ^ lfsr_pt[0];
  always_ff @(posedge clk_25m or negedge rst_n) begin
    if (!rst_n) lfsr_pt <= 128'hDEADBEEFCAFEBABE_0123456789ABCDEF;
    else if (lfsr_pt_adv) lfsr_pt <= {lfsr_pt[126:0], lfsr_pt_fb};
  end

  // ── LFSR B: plaintext masks for phase 1 (different seed) ─────────────
  logic [127:0] lfsr_mask;
  logic         lfsr_mask_adv;
  wire          lfsr_mask_fb = lfsr_mask[127] ^ lfsr_mask[126] ^ lfsr_mask[120] ^ lfsr_mask[0];
  always_ff @(posedge clk_25m or negedge rst_n) begin
    if (!rst_n) lfsr_mask <= 128'hFEEDFACECAFED00D_AABBCCDD11223344;
    else if (lfsr_mask_adv) lfsr_mask <= {lfsr_mask[126:0], lfsr_mask_fb};
  end

  // ── LFSR C: TVLA fixed/random SELECTION (interleaved per encryption) ──
  // Independent PRNG (distinct seed) that randomly assigns EACH encryption to
  // the fixed or random class.  Interleaving fixed & random in time makes slow
  // drift (board self-heating shifting ring frequency) a COMMON-MODE effect
  // that cancels in the fixed-vs-random t-test, instead of biasing it — the
  // standard TVLA requirement (ISO 17825 / TCHES).  ~512 of each class per
  // phase (binomial over 1024).  Independent of lfsr_pt so the class label is
  // uncorrelated with the data.
  logic [15:0] sel_lfsr;
  logic        sel_adv;
  wire         sel_fb = sel_lfsr[15] ^ sel_lfsr[13] ^ sel_lfsr[12] ^ sel_lfsr[10];
  always_ff @(posedge clk_25m or negedge rst_n) begin
    if (!rst_n)        sel_lfsr <= 16'hC0DE;
    else if (sel_adv)  sel_lfsr <= {sel_lfsr[14:0], sel_fb};
  end

  // ── Campaign counters ─────────────────────────────────────────────────
  logic        phase_sel;   // 0=unprotected, 1=pt-masked
  logic [9:0]  enc_id;      // 0 .. N_ENC-1 (campaign length only; not class)
  logic        grp_sel;     // THIS encryption's class: 0=fixed, 1=random
  wire         group = grp_sel;   // latched per-encryption so base_pt==dbg_group

  // base plaintext (before optional masking)
  wire [AES_BLOCK_WIDTH-1:0] base_pt = group ? lfsr_pt : PT_FIXED;
  // actual AES input: phase 0 direct, phase 1 XOR with fresh mask
  wire [AES_BLOCK_WIDTH-1:0] actual_pt = phase_sel ? (base_pt ^ lfsr_mask) : base_pt;

  // ── AES-256 core ARRAY (signal amplification) ────────────────────────
  // N_CORES identical cores all encrypt the SAME plaintext in lockstep, so
  // their data-dependent switching (and supply droop) ADD COHERENTLY -> ~N x
  // the leakage signal at the on-chip sensor, lifting a single small core's
  // sub-threshold droop above the RO sensor's noise floor.  (* dont_touch *)
  // stops Vivado from merging the identical cores into one.  ct/done come from
  // core 0 (all cores produce the identical ciphertext -> KAT ct_xor unchanged).
  localparam int unsigned N_CORES = 5;
  logic         aes_start;
  (* keep *) logic [AES_BLOCK_WIDTH-1:0] ct;  // (* keep *): prevents optimisation
  logic         aes_done;

  logic [AES_BLOCK_WIDTH-1:0] ct_arr   [N_CORES];
  logic                       done_arr [N_CORES];
  for (genvar c = 0; c < N_CORES; c++) begin : g_core
    (* dont_touch = "true" *)
    aes256_core u_aes (
      .clk        (clk_25m),
      .rst_n      (rst_n),
      .start      (aes_start),
      .key        (AES_KEY),
      .plaintext  (actual_pt),
      .ciphertext (ct_arr[c]),
      .done       (done_arr[c])
    );
  end
  assign ct       = ct_arr[0];
  assign aes_done = done_arr[0];

  // Ciphertext XOR checksum — included in UART frame to keep AES in netlist
  // and allow the host to verify KAT on the fixed-PT / phase-0 group.
  function automatic logic [7:0] xor16b(input logic [127:0] v);
    logic [7:0] r;
    r = '0;
    for (int i = 0; i < 16; i++) r ^= v[8*i +: 8];
    return r;
  endfunction
  wire [7:0] ct_xor = xor16b(ct);

  // ── On-chip power proxy sensor (SIM_MODE=0: gated RO energy counter) ───
  // `meas_gate` is held high for exactly the AES computation so the sensor
  // integrates ring-oscillator edges (∝ supply droop ∝ switching energy)
  // over the whole encryption — far more sensitive than a free-running
  // window that mostly samples idle cycles.  Driven from the FSM below.
  logic [15:0] pp_sample;
  logic        pp_valid;
  logic        meas_gate;

  power_proxy_sensor #(
    .SIM_MODE     (1'b0),
    .SENSOR_WINDOW(8),
    .N_RO         (16),
    .RO_NOMINAL   (16'd1024),
    .DROOP_SHIFT  (2),
    .LFSR_SEED    (16'hACE1)
  ) u_proxy (
    .clk                (clk_25m),
    .rst_n              (rst_n),
    .enable             (meas_gate),
    .sim_activity       (16'd0),
    .power_proxy_sample (pp_sample),
    .sample_valid       (pp_valid)
  );

  // ── UART transmitter ──────────────────────────────────────────────────
  logic [7:0] tx_data;
  logic       tx_valid, tx_ready;

  uart_tx #(.CLK_HZ(25_000_000), .BAUD(115_200)) u_uart (
    .clk   (clk_25m),
    .rst_n (rst_n),
    .data  (tx_data),
    .valid (tx_valid),
    .ready (tx_ready),
    .tx    (uart_txd)
  );

  // ── UART frame [0xA5, phase, group, pp_hi, pp_lo, ct_xor, 0x5A] ──────
  logic [7:0] frame [0:6];
  logic [2:0] tx_idx;

  // ── ILA capture taps (read over JTAG; UART link is dead on this host) ──
  // One strobe per encryption with the same {phase, group, pp_sample} the
  // UART frame carried.  The on-chip ILA stores only when dbg_strobe=1
  // (storage qualification), so 2000 encryptions -> 2000 stored samples.
  (* mark_debug = "true" *) logic [15:0] dbg_sample;
  (* mark_debug = "true" *) logic        dbg_phase;
  (* mark_debug = "true" *) logic        dbg_group;
  (* mark_debug = "true" *) logic [7:0]  dbg_ctxor;
  (* mark_debug = "true" *) logic        dbg_strobe;

  // ── Main FSM ──────────────────────────────────────────────────────────
  typedef enum logic [3:0] {
    S_IDLE, S_WARMUP, S_START, S_WAIT_DONE,
    S_WAIT_SAMP, S_SEND, S_WAIT_TX, S_NEXT, S_DONE
  } state_e;
  state_e state;

  logic [7:0] warmup_cnt;
  logic       btn_q;
  // Fixed-width measurement-gate counter: AES-256 here is 14 rounds + setup
  // (~16 cycles); 24 covers it with margin.  Triggered at aes_start so it
  // spans the real computation regardless of the core's held-`done` handshake.
  localparam int unsigned GATE_LEN = 24;
  logic [5:0] gate_cnt;

  always_ff @(posedge clk_25m or negedge rst_n) begin
    if (!rst_n) begin
      state         <= S_IDLE;
      phase_sel     <= 1'b0;
      enc_id        <= '0;
      aes_start     <= 1'b0;
      lfsr_pt_adv   <= 1'b0;
      lfsr_mask_adv <= 1'b0;
      tx_valid      <= 1'b0;
      tx_data       <= 8'h00;
      tx_idx        <= 3'd0;
      warmup_cnt    <= 8'd0;
      btn_q         <= 1'b0;
      gate_cnt      <= 6'd0;
      grp_sel       <= 1'b0;
      sel_adv       <= 1'b0;
      dbg_sample    <= 16'd0;
      dbg_phase     <= 1'b0;
      dbg_group     <= 1'b0;
      dbg_ctxor     <= 8'd0;
      dbg_strobe    <= 1'b0;
    end else begin
      aes_start     <= 1'b0;
      lfsr_pt_adv   <= 1'b0;
      lfsr_mask_adv <= 1'b0;
      tx_valid      <= 1'b0;
      dbg_strobe    <= 1'b0;
      sel_adv       <= 1'b0;
      btn_q         <= btn_start;
      if (gate_cnt != 6'd0) gate_cnt <= gate_cnt - 6'd1;  // S_START reloads it

      case (state)

        S_IDLE: begin
          if (btn_start && !btn_q) begin   // rising edge on BTNU
            phase_sel  <= 1'b0;
            enc_id     <= '0;
            warmup_cnt <= 8'd0;
            state      <= S_WARMUP;
          end
        end

        S_WARMUP: begin
          // ~256 × 40 ns = 10 µs: lets RO stabilise after reset/phase switch
          if (warmup_cnt == 8'hFF) state <= S_START;
          else warmup_cnt <= warmup_cnt + 8'd1;
        end

        S_START: begin
          aes_start     <= 1'b1;
          lfsr_pt_adv   <= 1'b1;   // advance for next random PT
          lfsr_mask_adv <= 1'b1;   // advance for next mask (phase 1)
          sel_adv       <= 1'b1;   // advance the class-selection PRNG
          grp_sel       <= sel_lfsr[0];   // latch THIS encryption's class (held through encryption)
          gate_cnt      <= 6'(GATE_LEN);  // open measurement gate over the AES compute
          state         <= S_WAIT_DONE;
        end

        S_WAIT_DONE: begin
          if (aes_done) state <= S_WAIT_SAMP;
        end

        S_WAIT_SAMP: begin
          if (pp_valid) begin
            frame[0] <= 8'hA5;
            frame[1] <= {7'b0, phase_sel};
            frame[2] <= {7'b0, group};
            frame[3] <= pp_sample[15:8];
            frame[4] <= pp_sample[7:0];
            frame[5] <= ct_xor;
            frame[6] <= 8'h5A;
            tx_idx   <= 3'd0;
            // ILA capture: latch this encryption's reading + 1-cycle strobe
            dbg_sample <= pp_sample;
            dbg_phase  <= phase_sel;
            dbg_group  <= group;
            dbg_ctxor  <= ct_xor;
            dbg_strobe <= 1'b1;
            state    <= S_SEND;
          end
        end

        S_SEND: begin
          if (tx_ready) begin
            tx_data  <= frame[tx_idx];
            tx_valid <= 1'b1;
            if (tx_idx == 3'd6)
              state <= S_WAIT_TX;
            else
              tx_idx <= tx_idx + 3'd1;
          end
        end

        S_WAIT_TX: begin
          if (tx_ready) state <= S_NEXT;
        end

        S_NEXT: begin
          if (enc_id == 10'(N_ENC - 1)) begin
            if (!phase_sel) begin
              phase_sel  <= 1'b1;
              enc_id     <= '0;
              warmup_cnt <= 8'd0;
              state      <= S_WARMUP;
            end else begin
              state <= S_DONE;
            end
          end else begin
            enc_id <= enc_id + 10'd1;
            state  <= S_START;
          end
        end

        S_DONE: ;

      endcase
    end
  end

  // Measurement gate: a fixed GATE_LEN-cycle pulse opened at aes_start so the
  // power_proxy_sensor integrates ring edges over the full AES computation.
  // (A level decode of S_WAIT_DONE would be ~1 cycle: the core holds `done`
  // high until the next start, so S_WAIT_DONE exits immediately.)
  assign meas_gate = (gate_cnt != 6'd0);

  assign led[0] = (state != S_IDLE && state != S_DONE);
  assign led[1] = phase_sel;
  assign led[2] = (state == S_DONE);
  assign led[3] = 1'b0;

endmodule : v84_fpga_top
