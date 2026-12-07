# HUD terminal 0x82/0 (iDrive 5/6, opt-in)

On an F-series car the instrument cluster hosts the **HUD terminal**, MOST FBlock `0x82` instance `0`. The head unit draws in
the HUD through it: HmiMain3D's HUD settings (`CPxyHUD_Terminal`) set its properties, and the factory navigation sends the
guidance picture, the street name and the distance as drawing calls. IDEmu does not register this FBlock by default, so in the
emulator the HMI has no terminal to talk to.

With `IDEMU_HUD_DEVICES=1` the virtual V850 registers `0x82/0` and answers like a cluster (`idemu/most.py`, `MostHudTerminal`),
and the **Cluster and HUD** tab draws what reaches it.

## Turning it on

The head unit talks to the terminal only when its coding has a HUD: `HEADUP_DISPLAY` = 1 (**Head-up display menu** in the Coding
tab). With it off, the HMI did not subscribe to `0x82/0` at all. With it on (and the other `HUD_*` keys of a car with a HUD),
the HMI subscribed to `C01` and `C02` at boot, and the HUD settings appeared under My Vehicle → iDrive settings → Instruments →
Head-Up Display.

Start the server with the variable set, for example `IDEMU_HUD_DEVICES=1 python3 -m idemu gui`. (`IDEMU_MOST_DEVICES=all`
registers it too.) The terminal is registered when the guest's `most` first contacts the V850, so it has to be in place at a full
boot: the snapshot key includes the flag, and the first start after turning it on or off is a full boot. Snapshot boots after that
keep it.

It stays opt-in. In five full boots with an earlier version of it, the HMI exited early at auto power-on three times, against
none in three boots without it. That is too few boots to tell whether the terminal is the cause.

Without the variable the registered devices, the snapshot key and the tab stay as before. The tap of messages to `0xE0` and
`0xE1` (always registered) is kept either way, and the tab asks `/api/hud` every 2 s whether the terminal is there.

## What it answers

* **Calls** (methods, StartResultAck op 6): a ResultAck (op 0x0D) 0.25 s later, in the order of the calls, carrying the call's
  own data. The exceptions:
  * `C04` ImageGetSize `handle` answers `handle width height`. The sizes are: h1 250×89 (the panel), h2 250×27, h3 68×25,
    h4 31×22, h5–h8 120×72 (the navigation picture), h9–h10 184×17.
  * `C04` for another handle answers ErrorAck `handle 06 01`.
  * `C04` in the 3-byte form `handle 01` answers Error (op 0x0F) `05` at once.
  * `C05` ImageAddBitmap answers `handle id 01`.
* **Properties** (Set, SetGet, Get): the last value per function, answered with Status (op 0x0C) to the sender and to the
  subscriber. `C01` (HUD selection) starts as `5c 78`.

`C01`, the sizes, the two `C04` forms and the 0.25 s delay are what an F80 M3's cluster (6WA) answered on a real car. Other
clusters differ: a 6WB cluster, for one, has other sizes. The echo and the `C05` answer follow what other cars answered.

## What it draws

The terminal keeps a scene of what was asked of it:

* visibility (`204`, and the double-buffer swap `20E`);
* texts (`210`: UTF-16BE or ISO-8859-15);
* bars (`227`);
* polygons (`21D`) and circles or arcs (`21E` takes a radius, `C09` a diameter);
* the styles that apply to what follows: `218` line colour (a guess), `219` line width, `21B` fill colour, `21C` fill mode;
* clearing (`220`, and `203` Reset);
* RLE32 pictures (`C05`), decoded at the handle's width;
* positions (`C06`).

The **Cluster and HUD** tab shows a **HUD from the head unit (terminal 82/00)** panel while the terminal is registered, and paints
the scene beside the cluster's own speed. **Handle frames** outlines each handle.

Some of the drawing is guessed:

* the size of each element comes from the terminal;
* where each element sits is a guess from photos;
* colours 0 and 1 are the ones that car showed, colours 4–7 were almost invisible there and colours 16–31 showed nothing; colour
  10 is drawn near black, because the factory navigation draws holes with it; the other colours are guesses;
* the panel (h1) is taken to show or hide the rest.

IDEmu's firmware disk has no navigation. In the emulator the HUD settings menu only changes properties (`C01`, `C02`), and the
only things that draw are programs in the guest that call `0x82/0` themselves.

## API

* `GET /api/hud?n=50`: the terminal's state, which is the calls per function, the properties, the CreateInstance names, the
  elements, the subscriptions and the last `n` calls with their answers. It also returns the `scene` the tab paints and
  `enabled`, which is whether `0x82/0` is registered.
* `GET /api/most/tap?since=0&limit=500` returns `{"seq":N,"messages":[{seq,t,dst,src,fblock,inst,func,op,data}]}`: everything the
  head unit sent to the cluster's FBlocks (`0x82`, Kombi `0xE0`, HUD `0xE1`), Notification subscriptions included, in order.
  * It keeps a ring of the last 4000 messages; `data` is hex.
  * `seq` is the number of the last message returned, or the latest number when none is newer, so ask again with `since=seq`.
  * HMIEmu's `bridge idemu --raw-most` reads this shape and passes the messages on to an emulated cluster.
  * The tap works with or without the HUD terminal.

Both endpoints answer 409 unless an iDrive 5/6 environment is running with the virtual V850.
