(* Arbitrage pricing core.

   Pure functions only: no network, no clock, no randomness. Every input that
   changes the answer is an argument, so the Python reference in
   src/arb/pricing.py must give the same numbers (tests/test_arb_parity.py).

   Conventions (shared with Python):
   - A book side is a list of levels, best first: asks ascending, bids descending.
   - Fees are fractions (10 bps = 0.001), charged in quote currency on the
     traded notional of each fill (taker model). Exchanges that charge the fee
     in the received asset differ slightly; that difference is not modelled.
   - Nothing here assumes a fill: these are the prices a taker order of that
     size WOULD see on the snapshot given. Latency and queue effects are
     outside this module. *)

type level = { px : float; qty : float }

exception Invalid of string

let check_side name ~ascending levels =
  let rec go prev = function
    | [] -> ()
    | l :: rest ->
      if not (Float.is_finite l.px && Float.is_finite l.qty) then
        raise (Invalid (name ^ ": non-finite level"));
      if l.px <= 0.0 || l.qty <= 0.0 then
        raise (Invalid (name ^ ": price and quantity must be > 0"));
      (match prev with
       | Some p when ascending && l.px < p -> raise (Invalid (name ^ ": asks not ascending"))
       | Some p when (not ascending) && l.px > p -> raise (Invalid (name ^ ": bids not descending"))
       | _ -> ());
      go (Some l.px) rest
  in
  go None levels

let check_fee name f =
  if not (Float.is_finite f) || f < 0.0 || f >= 1.0 then
    raise (Invalid (name ^ ": fee must be in [0, 1)"))

(* ---------- 1. Cross-exchange: buy on venue A's asks, sell on venue B's bids ----------

   Walks both books together. A chunk is taken only while its marginal net edge
   per unit, bid*(1-fee_sell) - ask*(1+fee_buy), is at least min_edge * ask.
   Requires inventory already on both venues (quote on A, base on B); no
   transfer is modelled. *)

type cross_result = {
  filled : float;        (* base quantity crossed *)
  buy_notional : float;   (* sum ask*q, before fees *)
  sell_notional : float;  (* sum bid*q, before fees *)
  fees : float;           (* quote currency *)
  net : float;            (* sell_notional - buy_notional - fees *)
}

let cross ~fee_buy ~fee_sell ~min_edge ~max_qty asks bids =
  check_fee "fee_buy" fee_buy;
  check_fee "fee_sell" fee_sell;
  check_side "asks" ~ascending:true asks;
  check_side "bids" ~ascending:false bids;
  if not (Float.is_finite min_edge) then raise (Invalid "min_edge must be finite");
  if not (max_qty > 0.0) then raise (Invalid "max_qty must be > 0");
  let rec go asks bids ra rb acc =
    match asks, bids with
    | [], _ | _, [] -> acc
    | a :: asks', b :: bids' ->
      let ra = if ra <= 0.0 then a.qty else ra in
      let rb = if rb <= 0.0 then b.qty else rb in
      let left = max_qty -. acc.filled in
      if left <= 0.0 then acc
      else
        let edge = b.px *. (1.0 -. fee_sell) -. a.px *. (1.0 +. fee_buy) in
        if edge < min_edge *. a.px then acc
        else
          let q = Float.min left (Float.min ra rb) in
          let bn = a.px *. q and sn = b.px *. q in
          let f = bn *. fee_buy +. sn *. fee_sell in
          let acc = {
            filled = acc.filled +. q;
            buy_notional = acc.buy_notional +. bn;
            sell_notional = acc.sell_notional +. sn;
            fees = acc.fees +. f;
            net = acc.net +. (sn -. bn -. f);
          } in
          let ra = ra -. q and rb = rb -. q in
          let asks = if ra <= 0.0 then asks' else asks in
          let bids = if rb <= 0.0 then bids' else bids in
          go asks bids ra rb acc
  in
  go asks bids 0.0 0.0 { filled = 0.0; buy_notional = 0.0; sell_notional = 0.0; fees = 0.0; net = 0.0 }

(* ---------- 2. Triangular: three conversions on one venue ----------

   Buy  : spend `amount` of the pair's quote currency walking the asks; receive base.
   Sell : spend `amount` of the pair's base currency walking the bids; receive quote.
   The fee is taken from what is received. Returns None when the book is too thin
   to convert the whole amount (a partial cycle is not an arbitrage). *)

type side = Buy | Sell

let buy_with_quote amount asks =
  let rec go spend got = function
    | [] -> if spend > 1e-12 *. amount then None else Some got
    | l :: rest ->
      if spend <= 0.0 then Some got
      else
        let cost = l.px *. l.qty in
        if cost >= spend then Some (got +. spend /. l.px)
        else go (spend -. cost) (got +. l.qty) rest
  in
  go amount 0.0 asks

let sell_base amount bids =
  let rec go left got = function
    | [] -> if left > 1e-12 *. amount then None else Some got
    | l :: rest ->
      if left <= 0.0 then Some got
      else if l.qty >= left then Some (got +. left *. l.px)
      else go (left -. l.qty) (got +. l.qty *. l.px) rest
  in
  go amount 0.0 bids

let convert ~fee side amount levels =
  check_fee "fee" fee;
  (match side with
   | Buy -> check_side "asks" ~ascending:true levels
   | Sell -> check_side "bids" ~ascending:false levels);
  let r = match side with Buy -> buy_with_quote amount levels | Sell -> sell_base amount levels in
  Option.map (fun x -> x *. (1.0 -. fee)) r

let triangle ~start legs =
  if not (start > 0.0) then raise (Invalid "start must be > 0");
  if List.length legs <> 3 then raise (Invalid "triangle needs exactly 3 legs");
  List.fold_left
    (fun acc (fee, side, levels) ->
       match acc with None -> None | Some amt -> convert ~fee side amt levels)
    (Some start) legs

(* ---------- 3. Funding / basis carry: long spot, short perpetual ----------

   Reports components separately instead of one optimistic number:
   - entry_basis  = perp_bid / spot_ask - 1 (NOT counted as profit: a perpetual
     never expires, so convergence at exit is not guaranteed)
   - funding      = funding_rate * intervals_per_day * hold_days
     ASSUMES the current funding rate persists; positive funding is paid by
     longs to shorts, so the short perp leg receives it.
   - fees         = 2 * (fee_spot + fee_perp), entry and exit, taker.
   - net          = funding - fees, assuming the basis is unchanged at exit.
   - annualized   = net * 365 / hold_days (simple, not compounded). *)

type basis_result = {
  entry_basis : float;
  funding : float;
  fees_rt : float;
  net : float;
  annualized : float;
}

let basis ~spot_ask ~perp_bid ~fee_spot ~fee_perp ~funding_rate ~intervals_per_day ~hold_days =
  check_fee "fee_spot" fee_spot;
  check_fee "fee_perp" fee_perp;
  if not (spot_ask > 0.0 && perp_bid > 0.0) then raise (Invalid "prices must be > 0");
  if not (Float.is_finite funding_rate) then raise (Invalid "funding_rate must be finite");
  if not (intervals_per_day > 0.0 && hold_days > 0.0) then
    raise (Invalid "intervals_per_day and hold_days must be > 0");
  let funding = funding_rate *. intervals_per_day *. hold_days in
  let fees_rt = 2.0 *. (fee_spot +. fee_perp) in
  let net = funding -. fees_rt in
  { entry_basis = perp_bid /. spot_ask -. 1.0; funding; fees_rt; net;
    annualized = net *. 365.0 /. hold_days }
