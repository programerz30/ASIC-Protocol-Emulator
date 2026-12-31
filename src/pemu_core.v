// pemu_core : cycle-exact pin-and-timing processor (ISA v0.7, see ISA.md)
//
// Every instruction takes 1 cycle except WAIT/WAITR (k cycles) and WAITE
// (until the requested input edge). The Python model (model.py) is the golden
// reference: lockstep.py checks this file against it cycle for cycle.
//
// Instruction memory is outside the core: the core drives imem_addr and gets
// imem_data back in the same cycle (combinational read).
module pemu_core #(
    parameter AW = 8,             // program address width, 1..8 (memory has 2**AW words)
    parameter CORE_ID = 0         // this core's number, returned by the CORE instruction
) (
    input  wire        clk,
    input  wire        rst,        // synchronous, active high
    input  wire [7:0]  pins_in,    // raw inputs (go through a 2-flop synchronizer)
    output reg  [7:0]  pins_out,
    input  wire [2:0]  aux_in,     // open-drain bus lines as seen on the pins (synchronized too)
    output reg  [2:0]  aux_oe,     // bit n = 1: the chip pulls aux pin n low; 0: released
    output wire [AW-1:0] imem_addr,
    input  wire [15:0] imem_data,
    output reg         halted,
    // ---- shared resources (used when several cores run side by side)
    input  wire [31:0] mbx_rdata,  // the 4 mailbox bytes, slot 0 in bits 7:0
    output reg  [7:0]  claim_pins, // one-cycle strobes, valid the cycle AFTER the instruction ran
    output reg  [2:0]  claim_aux,
    output reg         mbx_we,
    output reg  [1:0]  mbx_idx,
    output reg  [7:0]  mbx_data
);

    // ---------------------------------------------------------------- opcodes
    localparam OP_NOP  = 4'h0, OP_LDI  = 4'h1, OP_ALU  = 4'h2, OP_ADDI = 4'h3,
               OP_OUT  = 4'h4, OP_OUTI = 4'h5, OP_PIN  = 4'h6, OP_IN   = 4'h7,
               OP_SAMP = 4'h8, OP_WAIT = 4'h9, OP_JMP  = 4'hA, OP_BRF  = 4'hB,
               OP_BRNF = 4'hC, OP_DJNZ = 4'hD, OP_EXT  = 4'hE, OP_HALT = 4'hF;

    localparam EXT_WAITE = 4'd0, EXT_GETD = 4'd1, EXT_WAITR = 4'd2,
               EXT_PULL  = 4'd3, EXT_FREE = 4'd4, EXT_ODH   = 4'd5,
               EXT_CLAIM = 4'd6, EXT_CLAIMA = 4'd7, EXT_MPUT = 4'd8, EXT_MGET = 4'd9,
               EXT_CORE  = 4'd10, EXT_BRZ = 4'd11, EXT_BRNZ = 4'd12,
               EXT_CRCW  = 4'd13, EXT_CRCR = 4'd14, EXT_CRCB = 4'd15;

    // ------------------------------------------------------------------ state
    reg [AW-1:0] pc;
    reg [7:0]  regs [0:3];
    reg        f;                  // flag, set by SAMP
    reg [7:0]  wait_left;          // remaining stall cycles
    reg [7:0]  sync0, sync1;       // 2-flop input synchronizer
    reg [2:0]  aux0, aux1;         // same for the aux inputs
    reg [7:0]  prev_seen;          // sync1 one cycle ago (for edge detection)
    reg [15:0] since;              // cycles since previous capture (saturating)
    reg [15:0] d;                  // last captured interval (saturating)
    reg [31:0] crc, poly;          // programmable 32-bit CRC unit (reflected, LSB first)

    assign imem_addr = pc;

    // ----------------------------------------------------------------- decode
    wire [3:0] op    = imem_data[15:12];
    wire [1:0] rd    = imem_data[11:10];
    wire [1:0] rs    = imem_data[9:8];
    wire [2:0] pin_n = imem_data[10:8];
    wire [7:0] imm   = imem_data[7:0];
    wire [3:0] func  = imem_data[3:0];

    wire [7:0] seen  = sync1;                  // what instructions see
    wire [7:0] a     = regs[rd];
    wire [7:0] b     = regs[rs];

    // ------------------------------------------------------------------- ALU
    reg [7:0] alu_y;
    always @(*) begin
        case (func)
            4'd0:    alu_y = b;
            4'd1:    alu_y = a + b;
            4'd2:    alu_y = a - b;
            4'd3:    alu_y = a & b;
            4'd4:    alu_y = a | b;
            4'd5:    alu_y = a ^ b;
            4'd6:    alu_y = ~a;
            4'd7:    alu_y = {a[6:0], 1'b0};
            4'd8:    alu_y = {1'b0, a[7:1]};
            4'd9:    alu_y = {f, a[7:1]};
            4'd10:   alu_y = {a[6:0], f};
            default: alu_y = a;                // illegal function: no change
        endcase
    end

    // ------------------------------------------------------------ edge detect
    wire       cur  = seen[pin_n];
    wire       prv  = prev_seen[pin_n];
    reg        edge_hit;
    always @(*) begin
        case (imem_data[5:4])
            2'd0:    edge_hit = ~prv &  cur;   // rise
            2'd1:    edge_hit =  prv & ~cur;   // fall
            2'd2:    edge_hit =  prv ^  cur;   // any
            default: edge_hit = 1'b0;
        endcase
    end

    // ---------------------------------------------------------------- control
    wire executing = !halted && (wait_left == 8'd0);
    wire capture   = executing && (op == OP_EXT) && (func == EXT_WAITE) && edge_hit;

    wire       pin_reg_bit = imem_data[3] ? regs[imem_data[5:4]][7] : regs[imem_data[5:4]][0];
    wire       pin_val = imem_data[7] ? pin_reg_bit : imem_data[6];
    wire [7:0] dec_new = a - 8'd1;             // DJNZ result
    wire       odh_bit = regs[imem_data[5:4]][7];   // ODH: MSB of the source register
    wire [7:0] reg54   = regs[imem_data[5:4]];      // register named in bits 5:4 (MPUT, CRCW, CRCB)
    wire [7:0] core_num = CORE_ID;
    /* verilator lint_off UNUSEDSIGNAL */   // the upper bits are unused when AW < 8
    wire [7:0] br_off = {{2{imem_data[9]}}, imem_data[9:4]};   // BRZ / BRNZ: 6-bit signed offset from the next instruction
    /* verilator lint_on UNUSEDSIGNAL */
    wire       crc_fb   = crc[0] ^ reg54[0];
    wire [31:0] crc_next = {1'b0, crc[31:1]} ^ (crc_fb ? poly : 32'd0);
    reg  [7:0]  crc_byte;                           // CRCR: the selected byte of the CRC register
    always @(*) begin
        case (imem_data[9:8])
            2'd0:    crc_byte = crc[7:0];
            2'd1:    crc_byte = crc[15:8];
            2'd2:    crc_byte = crc[23:16];
            default: crc_byte = crc[31:24];
        endcase
    end
    reg  [7:0] mbx_sel;                             // MGET: the selected mailbox byte
    always @(*) begin
        case (imem_data[9:8])
            2'd0:    mbx_sel = mbx_rdata[7:0];
            2'd1:    mbx_sel = mbx_rdata[15:8];
            2'd2:    mbx_sel = mbx_rdata[23:16];
            default: mbx_sel = mbx_rdata[31:24];
        endcase
    end
    wire [2:0] aux_mask = 3'b001 << pin_n;          // one-hot select of aux pin n (0 if n > 2)
    wire       aux_bit  = |(aux1 & aux_mask);       // SAMPA: the selected aux line

    always @(posedge clk) begin
        if (rst) begin
            pc <= {AW{1'b0}};
            regs[0] <= 8'd0; regs[1] <= 8'd0; regs[2] <= 8'd0; regs[3] <= 8'd0;
            f <= 1'b0;
            pins_out <= 8'd0;
            halted <= 1'b0;
            wait_left <= 8'd0;
            sync0 <= 8'd0; sync1 <= 8'd0; prev_seen <= 8'd0;
            aux0 <= 3'd0; aux1 <= 3'd0; aux_oe <= 3'd0;
            since <= 16'd0; d <= 16'd0;
            crc <= 32'd0; poly <= 32'd0;
            claim_pins <= 8'd0; claim_aux <= 3'd0; mbx_we <= 1'b0; mbx_idx <= 2'd0; mbx_data <= 8'd0;
        end else begin
            // ---- always running: synchronizer and edge timer
            sync0     <= pins_in;
            sync1     <= sync0;
            prev_seen <= sync1;
            aux0      <= aux_in;
            aux1      <= aux0;
            if (capture) begin
                d     <= (since == 16'hFFFF) ? 16'hFFFF : since + 16'd1;
                since <= 16'd0;
            end else if (since != 16'hFFFF) begin
                since <= since + 16'd1;
            end

            // ---- strobes toward the shared resources last for one cycle
            claim_pins <= 8'd0; claim_aux <= 3'd0; mbx_we <= 1'b0; mbx_idx <= 2'd0; mbx_data <= 8'd0;

            // ---- instruction execution
            if (halted) begin
                // stay halted
            end else if (wait_left != 8'd0) begin
                wait_left <= wait_left - 8'd1;
            end else begin
                pc <= pc + 1'b1;               // default: next instruction
                case (op)
                    OP_NOP:  ;
                    OP_LDI:  regs[rd] <= imm;
                    OP_ADDI: regs[rd] <= a + imm;
                    OP_ALU:  regs[rd] <= alu_y;
                    OP_OUT:  pins_out <= b;
                    OP_OUTI: pins_out <= imm;
                    OP_PIN:  pins_out[pin_n] <= pin_val;
                    OP_IN:   regs[rd] <= seen;
                    OP_SAMP: f <= imem_data[7] ? aux_bit : seen[pin_n];
                    OP_WAIT: wait_left <= imm - 8'd1;          // 0 means 256
                    OP_JMP:  pc <= imm[AW-1:0];
                    OP_BRF:  if (f)  pc <= imm[AW-1:0];
                    OP_BRNF: if (!f) pc <= imm[AW-1:0];
                    OP_DJNZ: begin
                        regs[rd] <= dec_new;
                        if (dec_new != 8'd0) pc <= imm[AW-1:0];
                    end
                    OP_EXT: begin
                        case (func)
                            EXT_WAITE: if (!edge_hit) pc <= pc;   // keep waiting
                            EXT_GETD:  regs[rd] <= imem_data[4] ? d[15:8] : d[7:0];
                            EXT_WAITR: wait_left <= b - 8'd1;     // 0 means 256
                            EXT_PULL:  aux_oe <= aux_oe |  aux_mask;
                            EXT_FREE:  aux_oe <= aux_oe & ~aux_mask;
                            EXT_ODH:   aux_oe <= odh_bit ? (aux_oe & ~aux_mask) : (aux_oe | aux_mask);
                            EXT_CLAIM: claim_pins <= imem_data[11:4];
                            EXT_CLAIMA: claim_aux <= imem_data[6:4];
                            EXT_MPUT:  begin mbx_we <= 1'b1; mbx_idx <= imem_data[9:8]; mbx_data <= reg54; end
                            EXT_MGET:  regs[rd] <= mbx_sel;
                            EXT_CORE:  regs[rd] <= core_num;
                            EXT_BRZ:   if (a == 8'd0) pc <= pc + 1'b1 + br_off[AW-1:0];
                            EXT_BRNZ:  if (a != 8'd0) pc <= pc + 1'b1 + br_off[AW-1:0];
                            EXT_CRCW:  case (imem_data[10:8])
                                           3'd0:    crc[7:0]    <= reg54;
                                           3'd1:    crc[15:8]   <= reg54;
                                           3'd2:    crc[23:16]  <= reg54;
                                           3'd3:    crc[31:24]  <= reg54;
                                           3'd4:    poly[7:0]   <= reg54;
                                           3'd5:    poly[15:8]  <= reg54;
                                           3'd6:    poly[23:16] <= reg54;
                                           default: poly[31:24] <= reg54;
                                       endcase
                            EXT_CRCR:  regs[rd] <= crc_byte;
                            EXT_CRCB:  crc <= crc_next;
                            default:   ;
                        endcase
                    end
                    OP_HALT: begin
                        halted <= 1'b1;
                        pc <= pc;
                    end
                    default: ;
                endcase
            end
        end
    end

`ifdef FORMAL
    // ====================================================================================
    // Formal properties, proved for ALL instruction sequences and ALL inputs (see formal/).
    // They are compiled only by the formal tools (-D FORMAL), never in simulation or synthesis.
    // ====================================================================================
    reg        f_valid = 1'b0;                  // false only in the very first cycle
    always @(posedge clk) f_valid <= 1'b1;
    always @(*) if (!f_valid) assume(rst);      // the design starts in reset

    // what things were in the previous cycle
    reg [15:0]   f_instr;
    reg          f_rst, f_exec, f_halted;
    reg [AW-1:0] f_pc;
    reg [7:0]    f_wait, f_out;
    reg [2:0]    f_aux;
    always @(posedge clk) begin
        f_instr <= imem_data;   f_rst <= rst;       f_exec <= executing;  f_halted <= halted;
        f_pc <= pc;             f_wait <= wait_left; f_out <= pins_out;   f_aux <= aux_oe;
    end

    wire [3:0] f_op   = f_instr[15:12];
    wire [3:0] f_func = f_instr[3:0];
    wire f_is_ext     = (f_op == OP_EXT);
    wire f_stalls     = (f_op == OP_WAIT) || (f_is_ext && f_func == EXT_WAITR);   // the only instructions longer than 1 cycle
    wire f_straight   = (f_op <= OP_IN) || (f_op == OP_SAMP) || (f_op == OP_WAIT)  // never changes the pc but by +1
                      || (f_is_ext && (f_func == EXT_GETD || f_func == EXT_WAITR || f_func == EXT_PULL ||
                                       f_func == EXT_FREE || f_func == EXT_ODH   || f_func == EXT_CLAIM ||
                                       f_func == EXT_CLAIMA || f_func == EXT_MPUT || f_func == EXT_MGET ||
                                       f_func == EXT_CORE || f_func == EXT_CRCW  || f_func == EXT_CRCR ||
                                       f_func == EXT_CRCB));
    wire f_writes_out = (f_op == OP_OUT) || (f_op == OP_OUTI) || (f_op == OP_PIN);
    wire f_writes_aux = f_is_ext && (f_func == EXT_PULL || f_func == EXT_FREE || f_func == EXT_ODH);

    always @(posedge clk) if (f_valid) begin
        // after a reset every register is in its reset state and the open-drain pins are released
        if (f_rst) begin
            assert(pc == 0);  assert(wait_left == 0);  assert(!halted);
            assert(pins_out == 0);  assert(aux_oe == 0);
            assert(claim_pins == 0 && claim_aux == 0 && !mbx_we);
        end else begin
            // P1  HALT is final: nothing about the core changes any more
            if (f_halted) begin
                assert(halted);  assert(pc == f_pc);  assert(pins_out == f_out);  assert(aux_oe == f_aux);
            end
            // P2  a stall counts down by exactly one per cycle and nothing else moves
            if (!f_halted && f_wait != 0) begin
                assert(wait_left == f_wait - 1);  assert(pc == f_pc);
                assert(pins_out == f_out);  assert(aux_oe == f_aux);
            end
            // P3  every instruction except WAIT / WAITR takes exactly one cycle: the next one runs immediately
            if (f_exec && !f_stalls && f_op != OP_HALT) assert(wait_left == 0);
            // P4  WAIT k occupies exactly k cycles (k = 0 means 256): k-1 stall cycles follow
            if (f_exec && f_op == OP_WAIT) assert(wait_left == f_instr[7:0] - 8'd1);
            // P4b HALT itself sets the halted flag and leaves the pc where it is
            if (f_exec && f_op == OP_HALT) begin assert(halted); assert(pc == f_pc); end
            // P5  ordinary instructions move the pc to the next word, never anywhere else
            if (f_exec && f_straight) assert(pc == f_pc + 1'b1);
            // P6  output pins change only through OUT / OUTI / SETP / CLRP / PUT; open-drain enables only through PULL / FREE / ODH
            if (!(f_exec && f_writes_out)) assert(pins_out == f_out);
            if (!(f_exec && f_writes_aux)) assert(aux_oe == f_aux);
            // P7  shared-resource strobes appear only the cycle after CLAIM / CLAIMA / MPUT
            if (claim_pins != 0) assert(f_exec && f_is_ext && f_func == EXT_CLAIM);
            if (claim_aux  != 0) assert(f_exec && f_is_ext && f_func == EXT_CLAIMA);
            if (mbx_we)          assert(f_exec && f_is_ext && f_func == EXT_MPUT);
        end
    end
`endif

endmodule
