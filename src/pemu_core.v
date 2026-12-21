`timescale 1ns/1ps
// pemu_core : cycle-exact pin-and-timing processor (ISA v0.3, see ISA.md)
//
// Every instruction takes 1 cycle except WAIT/WAITR (k cycles) and WAITE
// (until the requested input edge). The Python model (model.py) is the golden
// reference: lockstep.py checks this file against it cycle for cycle.
//
// Instruction memory is outside the core: the core drives imem_addr and gets
// imem_data back in the same cycle (combinational read).
module pemu_core #(
    parameter AW = 8              // program address width, 1..8 (memory has 2**AW words)
) (
    input  wire        clk,
    input  wire        rst,        // synchronous, active high
    input  wire [7:0]  pins_in,    // raw inputs (go through a 2-flop synchronizer)
    output reg  [7:0]  pins_out,
    input  wire [2:0]  aux_in,     // open-drain bus lines as seen on the pins (synchronized too)
    output reg  [2:0]  aux_oe,     // bit n = 1: the chip pulls aux pin n low; 0: released
    output wire [AW-1:0] imem_addr,
    input  wire [15:0] imem_data,
    output reg         halted
);

    // ---------------------------------------------------------------- opcodes
    localparam OP_NOP  = 4'h0, OP_LDI  = 4'h1, OP_ALU  = 4'h2, OP_ADDI = 4'h3,
               OP_OUT  = 4'h4, OP_OUTI = 4'h5, OP_PIN  = 4'h6, OP_IN   = 4'h7,
               OP_SAMP = 4'h8, OP_WAIT = 4'h9, OP_JMP  = 4'hA, OP_BRF  = 4'hB,
               OP_BRNF = 4'hC, OP_DJNZ = 4'hD, OP_EXT  = 4'hE, OP_HALT = 4'hF;

    localparam EXT_WAITE = 4'd0, EXT_GETD = 4'd1, EXT_WAITR = 4'd2,
               EXT_PULL  = 4'd3, EXT_FREE = 4'd4, EXT_ODH   = 4'd5;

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

endmodule
