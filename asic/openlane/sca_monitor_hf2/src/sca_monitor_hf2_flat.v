module power_proxy_sensor (
	clk,
	rst_n,
	enable,
	sim_activity,
	power_proxy_sample,
	sample_valid
);
	reg _sv2v_0;
	parameter [0:0] SIM_MODE = 1'b1;
	parameter [31:0] SENSOR_WINDOW = 8;
	parameter [31:0] N_RO = 8;
	parameter [15:0] RO_NOMINAL = 16'd1024;
	parameter [31:0] RO_STAGES = 3;
	parameter [31:0] PRESCALE = 2;
	parameter [31:0] CW = 14;
	parameter [31:0] DROOP_SHIFT = 2;
	parameter [15:0] LFSR_SEED = 16'hace1;
	input wire clk;
	input wire rst_n;
	input wire enable;
	input wire [15:0] sim_activity;
	output reg [15:0] power_proxy_sample;
	output reg sample_valid;
	localparam [31:0] WCW = (SENSOR_WINDOW <= 1 ? 1 : $clog2(SENSOR_WINDOW));
	reg [WCW - 1:0] wctr;
	reg [15:0] lfsr;
	function automatic [WCW - 1:0] sv2v_cast_13AA5;
		input reg [WCW - 1:0] inp;
		sv2v_cast_13AA5 = inp;
	endfunction
	wire window_end = wctr == sv2v_cast_13AA5(SENSOR_WINDOW - 1);
	wire lfsr_fb = ((lfsr[15] ^ lfsr[13]) ^ lfsr[12]) ^ lfsr[10];
	function automatic signed [WCW - 1:0] sv2v_cast_13AA5_signed;
		input reg signed [WCW - 1:0] inp;
		sv2v_cast_13AA5_signed = inp;
	endfunction
	always @(posedge clk or negedge rst_n)
		if (!rst_n) begin
			wctr <= 1'sb0;
			lfsr <= LFSR_SEED;
		end
		else if (enable) begin
			wctr <= (window_end ? {WCW {1'sb0}} : wctr + sv2v_cast_13AA5_signed(1));
			lfsr <= {lfsr[14:0], lfsr_fb};
		end
	function automatic [CW - 1:0] sv2v_cast_3D2D3;
		input reg [CW - 1:0] inp;
		sv2v_cast_3D2D3 = inp;
	endfunction
	generate
		if (SIM_MODE) begin : g_sim
			wire [15:0] droop = sim_activity >> DROOP_SHIFT;
			wire [15:0] dither = {14'b00000000000000, lfsr[1:0]};
			always @(posedge clk or negedge rst_n)
				if (!rst_n) begin
					power_proxy_sample <= 1'sb0;
					sample_valid <= 1'b0;
				end
				else begin
					sample_valid <= 1'b0;
					if (enable && window_end) begin
						power_proxy_sample <= droop + dither;
						sample_valid <= 1'b1;
					end
				end
		end
		else begin : g_fpga
			localparam [31:0] SUMW = (CW + $clog2(N_RO)) + 1;
			wire [CW - 1:0] bin_now [0:N_RO - 1];
			reg [CW - 1:0] bin_start [0:N_RO - 1];
			function automatic [CW - 1:0] gray2bin;
				input reg [CW - 1:0] g;
				reg signed [31:0] k;
				for (k = 0; k < CW; k = k + 1)
					gray2bin[k] = ^(g >> k);
			endfunction
			genvar _gv_i_1;
			for (_gv_i_1 = 0; _gv_i_1 < N_RO; _gv_i_1 = _gv_i_1 + 1) begin : g_ring
				localparam i = _gv_i_1;
				(* keep = "true", ALLOW_COMBINATORIAL_LOOPS = "true" *) wire [RO_STAGES - 1:0] ring;
				assign ring[0] = enable & ~ring[RO_STAGES - 1];
				genvar _gv_s_1;
				for (_gv_s_1 = 1; _gv_s_1 < RO_STAGES; _gv_s_1 = _gv_s_1 + 1) begin : g_inv
					localparam s = _gv_s_1;
					assign ring[s] = ~ring[s - 1];
				end
				wire ro_clk = ring[RO_STAGES - 1];
				reg [PRESCALE:0] ripple;
				always @(posedge ro_clk or negedge rst_n)
					if (!rst_n)
						ripple[0] <= 1'b0;
					else
						ripple[0] <= ~ripple[0];
				genvar _gv_p_1;
				for (_gv_p_1 = 1; _gv_p_1 <= PRESCALE; _gv_p_1 = _gv_p_1 + 1) begin : g_pre
					localparam p = _gv_p_1;
					always @(posedge ripple[p - 1] or negedge rst_n)
						if (!rst_n)
							ripple[p] <= 1'b0;
						else
							ripple[p] <= ~ripple[p];
				end
				wire cnt_clk = ripple[PRESCALE];
				reg [CW - 1:0] bin_cnt;
				always @(posedge cnt_clk or negedge rst_n)
					if (!rst_n)
						bin_cnt <= 1'sb0;
					else
						bin_cnt <= bin_cnt + 1'b1;
				wire [CW - 1:0] gray = bin_cnt ^ (bin_cnt >> 1);
				reg [CW - 1:0] g_s1;
				reg [CW - 1:0] g_s2;
				always @(posedge clk or negedge rst_n)
					if (!rst_n) begin
						g_s1 <= 1'sb0;
						g_s2 <= 1'sb0;
					end
					else begin
						g_s1 <= gray;
						g_s2 <= g_s1;
					end
				assign bin_now[i] = gray2bin(g_s2);
			end
			reg [SUMW - 1:0] total;
			always @(*) begin
				if (_sv2v_0)
					;
				total = 1'sb0;
				begin : sv2v_autoblock_1
					reg signed [31:0] i;
					for (i = 0; i < N_RO; i = i + 1)
						begin : sv2v_autoblock_2
							reg [SUMW - 1:0] sv2v_tmp_cast;
							sv2v_tmp_cast = sv2v_cast_3D2D3(bin_now[i] - bin_start[i]);
							total = total + sv2v_tmp_cast;
						end
				end
			end
			reg gate_q;
			reg [2:0] settle;
			always @(posedge clk or negedge rst_n)
				if (!rst_n) begin
					begin : sv2v_autoblock_3
						reg signed [31:0] i;
						for (i = 0; i < N_RO; i = i + 1)
							bin_start[i] <= 1'sb0;
					end
					gate_q <= 1'b0;
					settle <= 3'd0;
					power_proxy_sample <= 1'sb0;
					sample_valid <= 1'b0;
				end
				else begin
					sample_valid <= 1'b0;
					gate_q <= enable;
					if (enable && !gate_q) begin
						begin : sv2v_autoblock_4
							reg signed [31:0] i;
							for (i = 0; i < N_RO; i = i + 1)
								bin_start[i] <= bin_now[i];
						end
						settle <= 3'd0;
					end
					else if (!enable && gate_q)
						settle <= 3'd4;
					else if (settle != 3'd0) begin
						settle <= settle - 3'd1;
						if (settle == 3'd1) begin
							power_proxy_sample <= total[15:0];
							sample_valid <= 1'b1;
						end
					end
				end
		end
	endgenerate
	initial _sv2v_0 = 0;
endmodule
module timing_counter (
	clk,
	rst_n,
	enable,
	op_start,
	op_done,
	timing_sample,
	timing_valid,
	timing_variance
);
	parameter [15:0] TOL = 16'd2;
	input wire clk;
	input wire rst_n;
	input wire enable;
	input wire op_start;
	input wire op_done;
	output reg [15:0] timing_sample;
	output reg timing_valid;
	output reg timing_variance;
	reg counting;
	reg [15:0] cnt;
	reg [15:0] ref_dur;
	reg ref_set;
	function automatic [15:0] absdiff;
		input reg [15:0] a;
		input reg [15:0] b;
		absdiff = (a >= b ? a - b : b - a);
	endfunction
	always @(posedge clk or negedge rst_n)
		if (!rst_n) begin
			counting <= 1'b0;
			cnt <= 1'sb0;
			ref_dur <= 1'sb0;
			ref_set <= 1'b0;
			timing_sample <= 1'sb0;
			timing_valid <= 1'b0;
			timing_variance <= 1'b0;
		end
		else begin
			timing_valid <= 1'b0;
			if (enable) begin
				if (op_start && !counting) begin
					counting <= 1'b1;
					cnt <= 16'd1;
				end
				else if (counting) begin
					if (op_done) begin
						counting <= 1'b0;
						timing_sample <= cnt;
						timing_valid <= 1'b1;
						if (!ref_set) begin
							ref_dur <= cnt;
							ref_set <= 1'b1;
							timing_variance <= 1'b0;
						end
						else
							timing_variance <= absdiff(cnt, ref_dur) > TOL;
					end
					else
						cnt <= cnt + 16'd1;
				end
			end
		end
endmodule
module feature_extractor_hw_pipe2 (
	clk,
	rst_n,
	sample,
	sample_valid,
	timing_sample,
	timing_valid,
	timing_variance,
	features,
	feature_valid,
	irq,
	s_axi_awaddr,
	s_axi_awvalid,
	s_axi_awready,
	s_axi_wdata,
	s_axi_wstrb,
	s_axi_wvalid,
	s_axi_wready,
	s_axi_bresp,
	s_axi_bvalid,
	s_axi_bready,
	s_axi_araddr,
	s_axi_arvalid,
	s_axi_arready,
	s_axi_rdata,
	s_axi_rresp,
	s_axi_rvalid,
	s_axi_rready
);
	reg _sv2v_0;
	parameter [31:0] FEATURE_WINDOW = 32;
	parameter [31:0] NUM_WHT = 8;
	parameter [31:0] VAR_SHIFT = 12;
	parameter [31:0] WHT_MAG_SHIFT = 4;
	input wire clk;
	input wire rst_n;
	input wire [15:0] sample;
	input wire sample_valid;
	input wire [15:0] timing_sample;
	input wire timing_valid;
	input wire timing_variance;
	localparam [31:0] security_pkg_FEATURE_COUNT = 16;
	localparam [31:0] security_pkg_FEATURE_WIDTH = 16;
	localparam [31:0] security_pkg_FEATURE_VECTOR_WIDTH = security_pkg_FEATURE_WIDTH * security_pkg_FEATURE_COUNT;
	output reg [security_pkg_FEATURE_VECTOR_WIDTH - 1:0] features;
	output reg feature_valid;
	output wire irq;
	localparam [31:0] security_pkg_AXI_ADDR_WIDTH = 32;
	input wire [31:0] s_axi_awaddr;
	input wire s_axi_awvalid;
	output reg s_axi_awready;
	localparam [31:0] security_pkg_AXI_DATA_WIDTH = 32;
	input wire [31:0] s_axi_wdata;
	localparam [31:0] security_pkg_AXI_STRB_WIDTH = 4;
	input wire [3:0] s_axi_wstrb;
	input wire s_axi_wvalid;
	output reg s_axi_wready;
	output reg [1:0] s_axi_bresp;
	output reg s_axi_bvalid;
	input wire s_axi_bready;
	input wire [31:0] s_axi_araddr;
	input wire s_axi_arvalid;
	output reg s_axi_arready;
	output reg [31:0] s_axi_rdata;
	output reg [1:0] s_axi_rresp;
	output reg s_axi_rvalid;
	input wire s_axi_rready;
	localparam [31:0] SCW = $clog2(FEATURE_WINDOW) + 1;
	localparam [31:0] LOGWIN = $clog2(FEATURE_WINDOW);
	localparam [31:0] LOGHALF = $clog2(FEATURE_WINDOW / 2);
	localparam [31:0] SCA_MAGIC = 32'h5ca00001;
	reg enable;
	reg irq_enable;
	reg [SCW - 1:0] scnt;
	reg [31:0] acc_sum;
	reg [47:0] acc_sumsq;
	reg [15:0] acc_min;
	reg [15:0] acc_max;
	reg signed [31:0] acc_wht [0:NUM_WHT - 1];
	reg [15:0] t_last;
	reg [15:0] t_min;
	reg [15:0] t_max;
	reg t_seen;
	reg t_viol;
	reg [15:0] sq_pp_hh;
	reg [15:0] sq_pp_hl;
	reg [15:0] sq_pp_ll;
	reg sqm_v;
	reg [31:0] sq_q;
	reg sq_v;
	reg c1_v;
	reg c2_v;
	reg c2b_v;
	reg c3_v;
	reg c3b_v;
	reg last_seen;
	reg last_seen2;
	reg [15:0] m_mean;
	reg [31:0] m_ex2;
	reg [15:0] msq_pp_hh;
	reg [15:0] msq_pp_hl;
	reg [15:0] msq_pp_ll;
	reg [31:0] m_meansq;
	reg [31:0] var32_r;
	reg [15:0] s_min;
	reg [15:0] s_max;
	reg [15:0] s_tlast;
	reg [15:0] s_tjit;
	reg s_tviol;
	reg [31:0] m_whtabs [0:NUM_WHT - 1];
	reg [15:0] feat_reg [0:15];
	reg feature_ready;
	function automatic [15:0] clamp16;
		input reg [31:0] v;
		clamp16 = (v > 32'h0000ffff ? 16'hffff : v[15:0]);
	endfunction
	function automatic [11:0] sv2v_cast_12;
		input reg [11:0] inp;
		sv2v_cast_12 = inp;
	endfunction
	function automatic wht_sign;
		input reg [3:0] kbin;
		input reg [SCW - 1:0] idx;
		reg [11:0] prod;
		begin
			prod = (sv2v_cast_12(kbin) + 12'd1) * sv2v_cast_12(idx);
			wht_sign = prod[LOGHALF];
		end
	endfunction
	wire do_sample = enable && sample_valid;
	function automatic [SCW - 1:0] sv2v_cast_14961;
		input reg [SCW - 1:0] inp;
		sv2v_cast_14961 = inp;
	endfunction
	wire is_last = do_sample && (scnt == sv2v_cast_14961(FEATURE_WINDOW - 1));
	integer kk;
	function automatic signed [3:0] sv2v_cast_4_signed;
		input reg signed [3:0] inp;
		sv2v_cast_4_signed = inp;
	endfunction
	function automatic [15:0] sv2v_cast_16;
		input reg [15:0] inp;
		sv2v_cast_16 = inp;
	endfunction
	function automatic signed [SCW - 1:0] sv2v_cast_14961_signed;
		input reg signed [SCW - 1:0] inp;
		sv2v_cast_14961_signed = inp;
	endfunction
	function automatic [31:0] sv2v_cast_32;
		input reg [31:0] inp;
		sv2v_cast_32 = inp;
	endfunction
	always @(posedge clk or negedge rst_n)
		if (!rst_n) begin
			scnt <= 1'sb0;
			acc_sum <= 1'sb0;
			acc_sumsq <= 1'sb0;
			acc_min <= 16'hffff;
			acc_max <= 1'sb0;
			for (kk = 0; kk < NUM_WHT; kk = kk + 1)
				acc_wht[kk] <= 1'sb0;
			t_last <= 1'sb0;
			t_min <= 16'hffff;
			t_max <= 1'sb0;
			t_seen <= 1'b0;
			t_viol <= 1'b0;
			sq_pp_hh <= 1'sb0;
			sq_pp_hl <= 1'sb0;
			sq_pp_ll <= 1'sb0;
			sqm_v <= 1'b0;
			sq_q <= 1'sb0;
			sq_v <= 1'b0;
			last_seen <= 1'b0;
			last_seen2 <= 1'b0;
			c1_v <= 1'b0;
			c2_v <= 1'b0;
			c2b_v <= 1'b0;
			c3_v <= 1'b0;
			c3b_v <= 1'b0;
			m_mean <= 1'sb0;
			m_ex2 <= 1'sb0;
			msq_pp_hh <= 1'sb0;
			msq_pp_hl <= 1'sb0;
			msq_pp_ll <= 1'sb0;
			m_meansq <= 1'sb0;
			var32_r <= 1'sb0;
			s_min <= 1'sb0;
			s_max <= 1'sb0;
			s_tlast <= 1'sb0;
			s_tjit <= 1'sb0;
			s_tviol <= 1'b0;
			for (kk = 0; kk < NUM_WHT; kk = kk + 1)
				m_whtabs[kk] <= 1'sb0;
			feature_ready <= 1'b0;
			feature_valid <= 1'b0;
			for (kk = 0; kk < security_pkg_FEATURE_COUNT; kk = kk + 1)
				feat_reg[kk] <= 1'sb0;
		end
		else begin
			feature_valid <= 1'b0;
			sqm_v <= 1'b0;
			last_seen <= 1'b0;
			if (timing_valid) begin
				t_last <= timing_sample;
				if (!t_seen || (timing_sample < t_min))
					t_min <= timing_sample;
				if (!t_seen || (timing_sample > t_max))
					t_max <= timing_sample;
				t_seen <= 1'b1;
				if (timing_variance)
					t_viol <= 1'b1;
			end
			if (do_sample) begin
				acc_sum <= acc_sum + {16'b0000000000000000, sample};
				if (scnt == {SCW {1'sb0}}) begin
					acc_min <= sample;
					acc_max <= sample;
				end
				else begin
					if (sample < acc_min)
						acc_min <= sample;
					if (sample > acc_max)
						acc_max <= sample;
				end
				for (kk = 0; kk < NUM_WHT; kk = kk + 1)
					acc_wht[kk] <= acc_wht[kk] + (wht_sign(sv2v_cast_4_signed(kk), scnt) ? -$signed({16'b0000000000000000, sample}) : $signed({16'b0000000000000000, sample}));
				sq_pp_hh <= sv2v_cast_16(sample[15:8] * sample[15:8]);
				sq_pp_hl <= sv2v_cast_16(sample[15:8] * sample[7:0]);
				sq_pp_ll <= sv2v_cast_16(sample[7:0] * sample[7:0]);
				sqm_v <= 1'b1;
				scnt <= scnt + sv2v_cast_14961_signed(1);
				if (is_last)
					last_seen <= 1'b1;
			end
			if (sqm_v)
				sq_q <= (sv2v_cast_32({sq_pp_hh, 16'b0000000000000000}) + sv2v_cast_32({sq_pp_hl, 9'b000000000})) + sv2v_cast_32(sq_pp_ll);
			sq_v <= sqm_v;
			if (sq_v)
				acc_sumsq <= acc_sumsq + {16'b0000000000000000, sq_q};
			last_seen2 <= last_seen;
			c1_v <= last_seen2;
			if (c1_v) begin
				m_mean <= sv2v_cast_16(acc_sum >> LOGWIN);
				m_ex2 <= sv2v_cast_32(acc_sumsq >> LOGWIN);
				s_min <= acc_min;
				s_max <= acc_max;
				s_tlast <= t_last;
				s_tjit <= (t_seen ? t_max - t_min : 16'd0);
				s_tviol <= t_viol;
				for (kk = 0; kk < NUM_WHT; kk = kk + 1)
					m_whtabs[kk] <= (acc_wht[kk][31] ? ~acc_wht[kk] + 32'd1 : acc_wht[kk]);
				scnt <= 1'sb0;
				acc_sum <= 1'sb0;
				acc_sumsq <= 1'sb0;
				acc_min <= 16'hffff;
				acc_max <= 1'sb0;
				for (kk = 0; kk < NUM_WHT; kk = kk + 1)
					acc_wht[kk] <= 1'sb0;
				t_min <= 16'hffff;
				t_max <= 1'sb0;
				t_seen <= 1'b0;
				t_viol <= 1'b0;
			end
			c2_v <= c1_v;
			if (c2_v) begin
				msq_pp_hh <= sv2v_cast_16(m_mean[15:8] * m_mean[15:8]);
				msq_pp_hl <= sv2v_cast_16(m_mean[15:8] * m_mean[7:0]);
				msq_pp_ll <= sv2v_cast_16(m_mean[7:0] * m_mean[7:0]);
			end
			c2b_v <= c2_v;
			if (c2b_v)
				m_meansq <= (sv2v_cast_32({msq_pp_hh, 16'b0000000000000000}) + sv2v_cast_32({msq_pp_hl, 9'b000000000})) + sv2v_cast_32(msq_pp_ll);
			c3_v <= c2b_v;
			if (c3_v)
				var32_r <= (m_ex2 > m_meansq ? m_ex2 - m_meansq : 32'd0);
			c3b_v <= c3_v;
			if (c3b_v) begin
				feat_reg[0] <= m_mean;
				feat_reg[1] <= clamp16(var32_r >> VAR_SHIFT);
				feat_reg[2] <= s_min;
				feat_reg[3] <= s_max;
				feat_reg[4] <= s_max - s_min;
				feat_reg[5] <= s_tlast;
				feat_reg[6] <= s_tjit;
				feat_reg[7] <= {15'b000000000000000, s_tviol};
				for (kk = 0; kk < NUM_WHT; kk = kk + 1)
					feat_reg[8 + kk] <= clamp16(m_whtabs[kk] >> WHT_MAG_SHIFT);
				feature_valid <= 1'b1;
				feature_ready <= 1'b1;
			end
			if (((((s_axi_awready && s_axi_awvalid) && s_axi_wready) && s_axi_wvalid) && (s_axi_awaddr[7:0] == 8'h44)) && s_axi_wdata[2])
				feature_ready <= 1'b0;
		end
	always @(*) begin
		if (_sv2v_0)
			;
		features = 1'sb0;
		begin : sv2v_autoblock_1
			reg signed [31:0] i;
			for (i = 0; i < security_pkg_FEATURE_COUNT; i = i + 1)
				features[(security_pkg_FEATURE_VECTOR_WIDTH - 1) - (16 * i)-:16] = feat_reg[i];
		end
	end
	assign irq = feature_ready & irq_enable;
	localparam [1:0] security_pkg_AXI_RESP_OKAY = 2'b00;
	always @(posedge clk or negedge rst_n)
		if (!rst_n) begin
			s_axi_awready <= 1'b0;
			s_axi_wready <= 1'b0;
			s_axi_bvalid <= 1'b0;
			s_axi_bresp <= security_pkg_AXI_RESP_OKAY;
			enable <= 1'b1;
			irq_enable <= 1'b1;
		end
		else begin
			s_axi_awready <= (!s_axi_awready && s_axi_awvalid) && s_axi_wvalid;
			s_axi_wready <= (!s_axi_wready && s_axi_awvalid) && s_axi_wvalid;
			if (((s_axi_awready && s_axi_awvalid) && s_axi_wready) && s_axi_wvalid) begin
				if (s_axi_awaddr[7:0] == 8'h44) begin
					enable <= s_axi_wdata[0];
					irq_enable <= s_axi_wdata[1];
				end
				s_axi_bvalid <= 1'b1;
				s_axi_bresp <= security_pkg_AXI_RESP_OKAY;
			end
			else if (s_axi_bvalid && s_axi_bready)
				s_axi_bvalid <= 1'b0;
		end
	always @(posedge clk or negedge rst_n)
		if (!rst_n) begin
			s_axi_arready <= 1'b0;
			s_axi_rvalid <= 1'b0;
			s_axi_rresp <= security_pkg_AXI_RESP_OKAY;
			s_axi_rdata <= 1'sb0;
		end
		else begin
			s_axi_arready <= !s_axi_arready && s_axi_arvalid;
			if ((s_axi_arready && s_axi_arvalid) && !s_axi_rvalid) begin
				s_axi_rvalid <= 1'b1;
				s_axi_rresp <= security_pkg_AXI_RESP_OKAY;
				if (s_axi_araddr[7:0] <= 8'h3c)
					s_axi_rdata <= {16'b0000000000000000, feat_reg[s_axi_araddr[5:2]]};
				else
					case (s_axi_araddr[7:0])
						8'h40: s_axi_rdata <= {30'b000000000000000000000000000000, t_viol, feature_ready};
						8'h44: s_axi_rdata <= {30'b000000000000000000000000000000, irq_enable, enable};
						8'h48: s_axi_rdata <= SCA_MAGIC;
						default: s_axi_rdata <= 32'hdeadbeef;
					endcase
			end
			else if (s_axi_rvalid && s_axi_rready)
				s_axi_rvalid <= 1'b0;
		end
	initial _sv2v_0 = 0;
endmodule
module sca_monitor_hf2 (
	clk,
	rst_n,
	sim_activity,
	op_start,
	op_done,
	features,
	feature_valid,
	irq,
	s_axi_awaddr,
	s_axi_awvalid,
	s_axi_awready,
	s_axi_wdata,
	s_axi_wstrb,
	s_axi_wvalid,
	s_axi_wready,
	s_axi_bresp,
	s_axi_bvalid,
	s_axi_bready,
	s_axi_araddr,
	s_axi_arvalid,
	s_axi_arready,
	s_axi_rdata,
	s_axi_rresp,
	s_axi_rvalid,
	s_axi_rready
);
	parameter [0:0] SIM_MODE = 1'b1;
	parameter [31:0] SENSOR_WINDOW = 8;
	parameter [31:0] FEATURE_WINDOW = 32;
	input wire clk;
	input wire rst_n;
	input wire [15:0] sim_activity;
	input wire op_start;
	input wire op_done;
	localparam [31:0] security_pkg_FEATURE_COUNT = 16;
	localparam [31:0] security_pkg_FEATURE_WIDTH = 16;
	localparam [31:0] security_pkg_FEATURE_VECTOR_WIDTH = security_pkg_FEATURE_WIDTH * security_pkg_FEATURE_COUNT;
	output wire [security_pkg_FEATURE_VECTOR_WIDTH - 1:0] features;
	output wire feature_valid;
	output wire irq;
	localparam [31:0] security_pkg_AXI_ADDR_WIDTH = 32;
	input wire [31:0] s_axi_awaddr;
	input wire s_axi_awvalid;
	output wire s_axi_awready;
	localparam [31:0] security_pkg_AXI_DATA_WIDTH = 32;
	input wire [31:0] s_axi_wdata;
	localparam [31:0] security_pkg_AXI_STRB_WIDTH = 4;
	input wire [3:0] s_axi_wstrb;
	input wire s_axi_wvalid;
	output wire s_axi_wready;
	output wire [1:0] s_axi_bresp;
	output wire s_axi_bvalid;
	input wire s_axi_bready;
	input wire [31:0] s_axi_araddr;
	input wire s_axi_arvalid;
	output wire s_axi_arready;
	output wire [31:0] s_axi_rdata;
	output wire [1:0] s_axi_rresp;
	output wire s_axi_rvalid;
	input wire s_axi_rready;
	wire [15:0] pp_sample;
	wire pp_valid;
	wire [15:0] t_sample;
	wire t_valid;
	wire t_var;
	power_proxy_sensor #(
		.SIM_MODE(SIM_MODE),
		.SENSOR_WINDOW(SENSOR_WINDOW)
	) u_power(
		.clk(clk),
		.rst_n(rst_n),
		.enable(1'b1),
		.sim_activity(sim_activity),
		.power_proxy_sample(pp_sample),
		.sample_valid(pp_valid)
	);
	timing_counter u_timing(
		.clk(clk),
		.rst_n(rst_n),
		.enable(1'b1),
		.op_start(op_start),
		.op_done(op_done),
		.timing_sample(t_sample),
		.timing_valid(t_valid),
		.timing_variance(t_var)
	);
	feature_extractor_hw_pipe2 #(.FEATURE_WINDOW(FEATURE_WINDOW)) u_feat(
		.clk(clk),
		.rst_n(rst_n),
		.sample(pp_sample),
		.sample_valid(pp_valid),
		.timing_sample(t_sample),
		.timing_valid(t_valid),
		.timing_variance(t_var),
		.features(features),
		.feature_valid(feature_valid),
		.irq(irq),
		.s_axi_awaddr(s_axi_awaddr),
		.s_axi_awvalid(s_axi_awvalid),
		.s_axi_awready(s_axi_awready),
		.s_axi_wdata(s_axi_wdata),
		.s_axi_wstrb(s_axi_wstrb),
		.s_axi_wvalid(s_axi_wvalid),
		.s_axi_wready(s_axi_wready),
		.s_axi_bresp(s_axi_bresp),
		.s_axi_bvalid(s_axi_bvalid),
		.s_axi_bready(s_axi_bready),
		.s_axi_araddr(s_axi_araddr),
		.s_axi_arvalid(s_axi_arvalid),
		.s_axi_arready(s_axi_arready),
		.s_axi_rdata(s_axi_rdata),
		.s_axi_rresp(s_axi_rresp),
		.s_axi_rvalid(s_axi_rvalid),
		.s_axi_rready(s_axi_rready)
	);
endmodule
