(* Expected values are worked out by hand in the comments, not by calling the
   function under test. Tolerance 1e-9 relative: only float rounding differs. *)
open Arbcore

let fails = ref 0
let close name exp got =
  let tol = 1e-9 *. Float.max 1.0 (Float.abs exp) in
  if Float.abs (exp -. got) > tol then begin
    incr fails; Printf.printf "FAIL %s: expected %.12g got %.12g\n" name exp got
  end else Printf.printf "ok   %s\n" name
let check name b = if b then Printf.printf "ok   %s\n" name else (incr fails; Printf.printf "FAIL %s\n" name)
let lv px qty = { px; qty }

let () =
  (* Cross, fees 10 bps each side.
     step 1: ask 100 x bid 102, q=1: edge 102*.999-100*1.001=1.798; fees .1+.102=.202
     step 2: ask 101 x bid 102 (0.5 left), q=.5: fees .0505+.051=.1015, net .3985
     step 3: ask 101 x bid 100.5: edge 100.3995-101.101 < 0 -> stop *)
  let r = cross ~fee_buy:0.001 ~fee_sell:0.001 ~min_edge:0.0 ~max_qty:10.0
      [lv 100. 1.; lv 101. 2.] [lv 102. 1.5; lv 100.5 1.] in
  close "cross qty" 1.5 r.filled;
  close "cross buy_notional" 150.5 r.buy_notional;
  close "cross sell_notional" 153.0 r.sell_notional;
  close "cross fees" 0.3035 r.fees;
  close "cross net" 2.1965 r.net;
  (* max_qty caps the walk *)
  let r = cross ~fee_buy:0.001 ~fee_sell:0.001 ~min_edge:0.0 ~max_qty:0.25
      [lv 100. 1.] [lv 102. 1.] in
  close "cross capped qty" 0.25 r.filled;
  close "cross capped net" (0.25 *. 1.798) r.net;
  (* fees eat the gap: 100.1 x 100.15 with 10 bps each side -> no trade *)
  let r = cross ~fee_buy:0.001 ~fee_sell:0.001 ~min_edge:0.0 ~max_qty:10.0
      [lv 100.1 1.] [lv 100.15 1.] in
  close "cross no-trade qty" 0.0 r.filled;
  (* min_edge 20 bps: edge 1.798 per unit on ask 100 is 179.8 bps -> trades; 200 bps -> not *)
  let r = cross ~fee_buy:0.001 ~fee_sell:0.001 ~min_edge:0.02 ~max_qty:10.0
      [lv 100. 1.] [lv 102. 1.] in
  close "cross min_edge blocks" 0.0 r.filled;
  check "cross rejects unsorted asks"
    (try ignore (cross ~fee_buy:0. ~fee_sell:0. ~min_edge:0. ~max_qty:1.
                   [lv 101. 1.; lv 100. 1.] [lv 102. 1.]); false with Invalid _ -> true);

  (* Triangle USDT -> BTC -> ETH -> USDT, 10 bps per leg.
     leg1 BUY BTCUSDT with 1000: 500 buys 0.01 at 50000, 500 buys 500/50100 at 50100
     leg2 BUY ETHBTC at 0.05: eth = btc / 0.05
     leg3 SELL ETHUSDT at 2510 *)
  let btc = (0.01 +. 500. /. 50100.) *. 0.999 in
  let eth = btc /. 0.05 *. 0.999 in
  let usdt = eth *. 2510. *. 0.999 in
  let legs = [ (0.001, Buy, [lv 50000. 0.01; lv 50100. 1.]);
               (0.001, Buy, [lv 0.05 100.]);
               (0.001, Sell, [lv 2510. 100.]) ] in
  (match triangle ~start:1000. legs with
   | Some x -> close "triangle final" usdt x
   | None -> check "triangle final" false);
  check "triangle too thin -> None" (triangle ~start:1e9 legs = None);

  (* Basis: funding 1 bp x 3/day x 30d = 0.009; fees 2*(0.001+0.0005)=0.003;
     net 0.006; annualized 0.006*365/30 = 0.073; entry basis 100.1/100-1 = 0.001 *)
  let b = basis ~spot_ask:100. ~perp_bid:100.1 ~fee_spot:0.001 ~fee_perp:0.0005
      ~funding_rate:0.0001 ~intervals_per_day:3. ~hold_days:30. in
  close "basis entry" 0.001 b.entry_basis;
  close "basis funding" 0.009 b.funding;
  close "basis fees" 0.003 b.fees_rt;
  close "basis net" 0.006 b.net;
  close "basis annualized" 0.073 b.annualized;

  if !fails > 0 then (Printf.printf "%d failure(s)\n" !fails; exit 1)
