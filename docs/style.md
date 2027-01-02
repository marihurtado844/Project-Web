# Visual style

One stylesheet, `static/css/style.css`, serves every page (home, results, login, register
and My searches), and every page has the same header, skip link and `main`. The design
follows the Figma file "Travel Comparison App". The font is Inter, self-hosted in
`static/fonts`.

## Tokens

All of them are CSS variables in `:root`. A new rule uses a token and does not write a raw
colour, size or shadow.

| Group | Tokens | Use |
| --- | --- | --- |
| Colour | `--ink`, `--text`, `--muted`, `--bg`, `--surface`, `--accent`, `--accent-ink`, `--tint` | Text, backgrounds and the one accent colour |
| Modes | `--flight`, `--coach`, `--train` | The colour of each mode, on cards and the map |
| Lines | `--border` (fields, 3:1), `--line`, `--line-strong`, `--line-soft` | Borders and dividers |
| States | `--error`, `--error-bg`, `--success`, `--ok-*`, `--warn-*`, `--info-bg` | Messages and chips such as Recommended and Estimated |
| Space | `--space-1` to `--space-7` (0.25 to 3 rem) | Margins, padding and gaps |
| Type | `--text-xs` to `--text-2xl` (0.8125 to 2.25 rem) | Font sizes |
| Depth | `--radius`, `--radius-sm`, `--shadow-md`, `--shadow-lg`, `--shadow-up` | Corners and shadows |

## Contrast

Text and its background are at least 4.5:1 (checked on 2 January 2027): muted text on the page
6.3, error 6.2, the Recommended chip 8.3, the Estimated chip 8.1, the accent ink on the tint 6.4.
Field borders are 3.2:1 on white and the focus ring is the ink colour.

## Components used on every page

- **Buttons:** primary (ink), secondary (outlined) and the accent call to action.
- **Cards:** `.option-card` for results and the same surface, border and radius for the
  forms and the lists in My searches.
- **Inputs:** one height, border and focus ring.
- **Chips:** `.chip` with a text label and a border; meaning never relies on colour alone.
