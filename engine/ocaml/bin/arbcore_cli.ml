(* Line protocol over stdin/stdout, one request per line, one reply per line.
   Space-separated tokens. A book side is "px@qty;px@qty;..." best first, or "-" if empty.
   Fees, edges and returns are fractions. Floats are printed with %.17g so the
   Python side gets them back bit-exact.

   CROSS fee_buy fee_sell min_edge max_qty <asks> <bids>
     -> OK qty buy_notional sell_notional fees net
   TRI start fee1 side1 book1 fee2 side2 book2 fee3 side3 book3   (side = BUY|SELL)
     -> OK final_amount            | NODEPTH
   BASIS spot_ask perp_bid fee_spot fee_perp funding_rate intervals_per_day hold_days
     -> OK entry_basis funding fees_rt net annualized
   PING -> PONG
   Any error -> ERR <message> (the process keeps running). *)

open Arbcore

let f s =
  match float_of_string_opt s with
  | Some x -> x
  | None -> raise (Invalid ("not a number: " ^ s))

let book s =
  if s = "-" then []
  else
    String.split_on_char ';' s
    |> List.filter (fun x -> x <> "")
    |> List.map (fun lv ->
        match String.split_on_char '@' lv with
        | [p; q] -> { px = f p; qty = f q }
        | _ -> raise (Invalid ("bad level: " ^ lv)))

let side = function
  | "BUY" -> Buy
  | "SELL" -> Sell
  | s -> raise (Invalid ("bad side: " ^ s))

let g = Printf.sprintf "%.17g"

let handle line =
  match String.split_on_char ' ' (String.trim line) |> List.filter (( <> ) "") with
  | ["PING"] -> "PONG"
  | ["CROSS"; fb; fs; me; mq; a; b] ->
    let r = cross ~fee_buy:(f fb) ~fee_sell:(f fs) ~min_edge:(f me) ~max_qty:(f mq) (book a) (book b) in
    String.concat " " ["OK"; g r.filled; g r.buy_notional; g r.sell_notional; g r.fees; g r.net]
  | ["TRI"; st; f1; s1; b1; f2; s2; b2; f3; s3; b3] ->
    let legs = [ (f f1, side s1, book b1); (f f2, side s2, book b2); (f f3, side s3, book b3) ] in
    (match triangle ~start:(f st) legs with
     | Some x -> "OK " ^ g x
     | None -> "NODEPTH")
  | ["BASIS"; sa; pb; fsp; fpp; fr; ipd; hd] ->
    let r = basis ~spot_ask:(f sa) ~perp_bid:(f pb) ~fee_spot:(f fsp) ~fee_perp:(f fpp)
        ~funding_rate:(f fr) ~intervals_per_day:(f ipd) ~hold_days:(f hd) in
    String.concat " " ["OK"; g r.entry_basis; g r.funding; g r.fees_rt; g r.net; g r.annualized]
  | [] -> "ERR empty request"
  | cmd :: _ -> "ERR unknown or malformed request: " ^ cmd

let () =
  try
    while true do
      let line = input_line stdin in
      let reply = try handle line with Invalid m -> "ERR " ^ m | e -> "ERR " ^ Printexc.to_string e in
      print_string reply;
      print_char '\n';
      flush stdout
    done
  with End_of_file -> ()
