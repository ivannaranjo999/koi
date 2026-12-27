# Vendored files of the dashboard

Served at `/vendor/<name>` (only the names in `assets.VENDOR`). No CDN. The kAI panel's files load on its first open and were
taken with `npm pack` on 2026-12-23. The only edit: the `sourceMappingURL` line of the two scripts is removed.

| files | npm package and version | licence |
| --- | --- | --- |
| `xterm.js`, `xterm.css` | `@xterm/xterm` 6.0.0 | MIT (`xterm.LICENSE`) |
| `addon-fit.js` | `@xterm/addon-fit` 0.11.0 | MIT (`addon-fit.LICENSE`) |
| `JetBrainsMono-{Regular,Bold}.woff2` | `jetbrains-mono` 1.0.6 (JetBrains' webfonts) | SIL OFL 1.1 (`JetBrainsMono.OFL.txt`, from `@fontsource/jetbrains-mono` 5.3.1) |
| `NerdSymbols.woff2` | `@azurity/pure-nerd-font` 3.0.5, `PureNerdFont.woff2` (Nerd Fonts v3.4.0, symbols only) | MIT; each icon set keeps its own licence: credits and all texts in `NerdSymbols.LICENSES.txt` |

## Page fonts

Declared in `css/fonts.css`. These two names (`assets.PAGE_FONTS`) are also served to a LAN device that is not paired yet,
so the pairing page has the same look. Taken on 2026-12-27 unchanged from the design demo's embedded woff2 (name table
versions: Newsreader 1.003, Schibsted Grotesk 1.100). The Newsreader italic is left out: no heading is italic.

| file | font and axes | licence |
| --- | --- | --- |
| `Newsreader.woff2` | Newsreader (16pt), weight 300-500 | SIL OFL 1.1 (`Newsreader.OFL.txt`) |
| `SchibstedGrotesk.woff2` | Schibsted Grotesk, weight 400-700 | SIL OFL 1.1 (`SchibstedGrotesk.OFL.txt`) |

Both cover Western European accents, "·", "…", "€" and "×". Neither has "≥", "≤", "✓", "●" or central European letters such
as "ł" and "š" (Schibsted Grotesk has "↑↓", not "→"): the system stack behind them draws those.

## sha256

```
df3f86c04988d8f7fc516db3e95ec6b630cdc67bec91fe4297c6f8e132be1037  JetBrainsMono-Bold.woff2
bceff0710e3a7fe5b3622265c48b6fbc055cf071df80ef5f36ffc69550296664  JetBrainsMono-Regular.woff2
403581b69dac5cff4079205e01c6b467e56af449ecbd7247693ddb1baafa005b  JetBrainsMono.OFL.txt
69083df8fbf7394415bd079875a17a78877890ad5127888c0365b9a3e8048ebc  NerdSymbols.LICENSES.txt
648bb40b8daded82ac1a51ab70db0fbe4c2b7b0eace7f5a87f0af7240d571cb3  NerdSymbols.woff2
865f0949b59fab5925506f80102dff3d12e8666412daf52d212db969d40adc25  Newsreader.OFL.txt
6e4f2958c3a7c4a80acde4e5a679abe7e01bc1e30b92be3c7a8b696ef401d101  Newsreader.woff2
18b1bb8bdffa8888589fc1db2e40716b60f4cacfd06b2d0bf74a9d1b004c744e  SchibstedGrotesk.OFL.txt
4c8b93f431d462c696e12b9d6a033feb3394d36e66e781357c496b95d8a75e05  SchibstedGrotesk.woff2
e256f01188af527e4d06d21d06fbf785ae9c50d4b328bf03cbe0ba7f0aa4228f  addon-fit.LICENSE
4df3789fa7bff5d545ba38462a8cd2f7460ba971021bce3f81c2870f937a201e  addon-fit.js
b569f629d00f2626a8100df2a1798210535621e42164dfd426a6fe5aac7b0ccd  xterm.LICENSE
854a7c0fb70e8b1a083c16797ab827299fb18744f5ad34f227b48337e33293c6  xterm.css
98d0973151aff2991d335b1adbbdac2e14da26341abe329d677d4c0034402bdf  xterm.js
```
