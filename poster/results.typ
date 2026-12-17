// result charts, nearest-song panel and conclusion (off by default, see build.py --results)
#import "style.typ": *
#import "arrows.typ": *

#let node(label, sub: none, fill: white, ink: navy, h: 14mm) = block(
  width: 100%, height: h, fill: fill, radius: 5mm, inset: (x: 8mm), stroke: none,
  align(horizon + left, text(size: 30pt, weight: "bold", fill: ink, label)),
)

#let results(t, sim) = {
  // was: two charts
  grid(columns: (1fr, 1fr), column-gutter: 14mm,
    {
      // G2
      heading-box(t.g2_h)
      v(6mm)
      let scale = 64mm
      let bar(v, c) = block(width: 38mm, height: v * scale, fill: c, radius: (top: 3mm))
      block(width: 100%, height: 118mm, fill: white, radius: 8mm, inset: 12mm, {
        grid(columns: (1fr, 1fr), column-gutter: 10mm, align: bottom,
          ..for (key, a, b) in (("easy", 0.76, 0.91), ("hard", 0.69, 0.89)) {
            (stack(dir: ttb,
              grid(columns: (1fr, 1fr), column-gutter: 4mm, align: bottom + center,
                stack(dir: ttb, spacing: 3mm, text(size: 30pt, weight: "bold", [#calc.round(a * 100)%]), bar(a, blue.lighten(35%))),
                stack(dir: ttb, spacing: 3mm, text(size: 30pt, weight: "bold", [#calc.round(b * 100)%]), bar(b, blue)),
              ),
              v(4mm),
              grid(columns: (1fr, 1fr), column-gutter: 4mm, align: center,
                text(size: 26pt, t.g2_labels.top1), text(size: 26pt, t.g2_labels.top3)),
              v(5mm),
              align(center, text(size: 32pt, weight: "bold", t.g2_labels.at(key))),
            ),)
          },
        )
      })
      v(4mm)
      caption(t.g2_cap)
    },
    {
      // G3
      heading-box(t.g3_h)
      v(6mm)
      let rows = (("folk", 1.00, false), ("ring", 0.75, true), ("speechmusic", 0.64, true), ("foreign", 0.52, true),
        ("talk", 0.25, false), ("fx", 0.21, false), ("crowd", 0.09, false), ("applause", 0.07, false), ("nature", 0.03, false))
      let full = 100mm
      block(width: 100%, height: 118mm, fill: white, radius: 8mm, inset: 12mm, {
        grid(columns: (auto, 1fr), column-gutter: 6mm, row-gutter: 2mm, align: horizon + left,
          ..for (k, v, weak) in rows {
            (text(size: 26pt, t.g3_groups.at(k)),
             block(width: 100%, height: 9mm, {
               place(left + horizon, block(width: v * full, height: 8mm, fill: if weak { amber } else { blue }, radius: (right: 2mm)))
               place(left + horizon, dx: v * full + 3mm, text(size: 26pt, weight: "bold", fmt2(v)))
             }),)
          },
        )
      })
      v(4mm)
      caption(t.g3_cap)
    },
  )
  v(5mm)

  // vector similarity: ranked neighbors and heatmap (only with data)
  if sim != none {
    heading-box(t.g4_h)
    v(5mm)
    block(width: 100%, height: 96mm, fill: white, radius: 8mm, inset: 10mm, {
      let genre-color(g, q) = if g == q { blue } else { amber }
      let side = 76mm
      grid(columns: (1fr, side), column-gutter: 12mm, align: (left + top, right + top),
        stack(spacing: 4mm,
          grid(columns: (1fr, 1fr), column-gutter: 10mm,
            ..for q in sim.queries {
              (block(width: 100%, {
                text(size: 30pt, weight: "bold", [#q.artist])
                v(1mm)
                grid(columns: (70mm, 1fr), row-gutter: 1.5mm, align: horizon + left,
                  ..for n in q.neighbors {
                    (text(size: 26pt, n.artist),
                     block(width: 100%, height: 9mm, {
                       place(left + horizon, block(width: n.score * 52mm, height: 8mm, fill: genre-color(n.genre, q.genre), radius: (right: 2mm)))
                       place(left + horizon, dx: n.score * 52mm + 2mm, text(size: 26pt, weight: "bold", fmt2(n.score)))
                     }),)
                  },
                )
              }),)
            },
          ),
          line(length: 100%, stroke: 0.5mm + paper),
          grid(columns: (auto, 1fr), column-gutter: 8mm, align: horizon,
            text(size: 54pt, weight: "bold", fill: blue, [#calc.round(sim.nn_same_genre_top1 * 100)%]),
            text(size: body, t.g4_stat),
          ),
        ),
        {
          let n = sim.matrix.len()
          let cell = side / n
          let off = sim.matrix.enumerate().map(((i, row)) => row.enumerate().filter(((j, _)) => j != i).map(((_, v)) => v)).flatten()
          let lo = calc.min(..off)
          let hi = calc.max(..off)
          let ramp = gradient.linear(paper, blue, navy)
          block(width: side, height: side, {
            for (i, row) in sim.matrix.enumerate() {
              for (j, v) in row.enumerate() {
                let r = if i == j { 1.0 } else { calc.clamp((v - lo) / (hi - lo), 0.0, 1.0) }
                place(top + left, dx: j * cell, dy: i * cell, rect(width: cell + 0.05mm, height: cell + 0.05mm, fill: ramp.sample(r * 100%), stroke: none))
              }
            }
          })
        },
      )
    })
    v(3mm)
    caption(t.g4_cap)
    v(5mm)
  }

  // und jetzt
  block(width: 100%, fill: navy, radius: 8mm, inset: 8mm, {
    grid(columns: (1fr, auto), column-gutter: 16mm, align: horizon,
      {
        text(size: 44pt, weight: "bold", fill: white, t.now_h)
        v(3mm)
        set text(size: body, fill: white)
        list(marker: text(fill: amber, [#sym.bullet]), t.now_result, t.now_limit, t.now_next)
      },
      grid(columns: 2, column-gutter: 10mm, align: center,
        ..for (file, label) in (("assets/qr_code.svg", t.qr_code), ("assets/qr_model.svg", t.qr_model)) {
          (stack(spacing: 4mm,
            block(fill: white, inset: 4mm, radius: 3mm, image(file, width: 28mm)),
            text(size: 28pt, weight: "bold", fill: white, label)),)
        },
      ),
    )
  })
  v(6mm)
}
