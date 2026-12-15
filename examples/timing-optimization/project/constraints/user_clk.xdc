# Target 300 MHz user clock (3.333 ns period) for prio_encoder64 timing closure.
create_clock -name user_clk -period 3.333 [get_ports clk]
