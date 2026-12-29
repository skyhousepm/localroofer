# Tracing roofs on air photos

You are one of six tracers. Each photo in `photos/` shows one building from straight above (City of Toronto air photo,
north up). The building to trace is the one under the yellow ring. Your traced outline is used as an independent
measurement of the roof's area seen from above, so precision matters: aim for every line within 3 pixels of the roof edge
(a pixel is about 3 to 5 cm).

Work only inside this folder (`photocheck/`). Do not open anything else under the parent folder: it holds another
measurement of the same roofs and your tracing has to be independent of it. Do not search the web for the buildings.

## For each photo ID you were given

1. Read `photos/ID.png`. White grid lines are every 50 px, labelled every 100 px along the top (x) and the left side (y).
   The labels are the coordinate system: give every point as [x, y] in those label coordinates.
2. Write `trace/ID.json`:
   {"outline": [[x,y], ...], "flat": [[[x,y], ...], ...], "attached": false, "hidden_pct": 0, "confident": true, "note": ""}
3. Run `python3 overlay.py ID` and Read `overlay/ID.png`: your outline (cyan, corners numbered) drawn on an enlarged crop,
   with grid lines every 25 px. Move every corner that is off, rewrite the JSON and run it again. Repeat until the cyan line
   sits on the roof edge all the way round; three rounds at most, then move on.

## What to trace

- `outline`: the outer edge of the roof covering of the marked building, corner by corner, in order. Include overhangs
  (trace the eave or gutter line, not the wall), and every roof that is part of the building: attached garage, porch roof,
  carport with a solid roof, bay and addition roofs, dormers (they are inside the outline anyway).
- Leave out: the neighbours' roofs, detached garages and sheds, decks, patios, open pergolas or trellises, fabric awnings,
  chimneys that stick out past the edge, and shadows. A shadow is darker ground or wall beside the roof; the roof edge is
  where the roofing material ends.
- A tree over the roof: continue the straight edges under it to where they must meet, and put the share of the outline's
  area that you could not see in `hidden_pct` (0 to 100).
- Semis and row houses (the marked roof continues into a neighbour's with no gap): trace the marked unit only, up to the
  dividing line as well as you can see it (a firewall, a change of shingle colour, the middle between two front doors or
  driveways), and set `attached` to true.
- `flat`: one polygon for each part of this roof that is clearly flat: a membrane, tar-and-gravel or flat metal surface
  with no ridge and no shingle pattern, such as a flat carport, a flat addition or a flat garage roof. Leave it empty when
  nothing is clearly flat. Flat parts are inside the outline too.
- `confident`: false when you could not settle where the edge is to within about 10 px on a good part of the outline
  (deep shadow, heavy tree cover, blur). Say why in `note`.
- If there is no building under the ring (an empty lot, a building site, a blank photo), write
  {"outline": [], "flat": [], "skip": true, "note": "why"}.

Use as many corners as the roof has; small jogs of under 10 px can be ignored. When you have done all your IDs, reply with
the number traced, the IDs you marked not confident or skipped, and anything about the photos that made tracing hard.
