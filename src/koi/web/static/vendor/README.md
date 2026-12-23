# Vendored files of the kAI panel

Served at `/vendor/<name>` (only the names in `assets.VENDOR`), loaded on the panel's first open. No CDN.
All were taken with `npm pack` on 2026-12-23. The only edit: the `sourceMappingURL` line of the two scripts is removed.

| files | npm package and version | licence |
| --- | --- | --- |
| `xterm.js`, `xterm.css` | `@xterm/xterm` 6.0.0 | MIT (`xterm.LICENSE`) |
| `addon-fit.js` | `@xterm/addon-fit` 0.11.0 | MIT (`addon-fit.LICENSE`) |
| `JetBrainsMono-{Regular,Bold}.woff2` | `jetbrains-mono` 1.0.6 (JetBrains' webfonts) | SIL OFL 1.1 (`JetBrainsMono.OFL.txt`, from `@fontsource/jetbrains-mono` 5.3.1) |
| `NerdSymbols.woff2` | `@azurity/pure-nerd-font` 3.0.5, `PureNerdFont.woff2` (Nerd Fonts v3.4.0, symbols only) | MIT; each icon set keeps its own licence: credits and all texts in `NerdSymbols.LICENSES.txt` |

## sha256

```
df3f86c04988d8f7fc516db3e95ec6b630cdc67bec91fe4297c6f8e132be1037  JetBrainsMono-Bold.woff2
bceff0710e3a7fe5b3622265c48b6fbc055cf071df80ef5f36ffc69550296664  JetBrainsMono-Regular.woff2
403581b69dac5cff4079205e01c6b467e56af449ecbd7247693ddb1baafa005b  JetBrainsMono.OFL.txt
69083df8fbf7394415bd079875a17a78877890ad5127888c0365b9a3e8048ebc  NerdSymbols.LICENSES.txt
648bb40b8daded82ac1a51ab70db0fbe4c2b7b0eace7f5a87f0af7240d571cb3  NerdSymbols.woff2
e256f01188af527e4d06d21d06fbf785ae9c50d4b328bf03cbe0ba7f0aa4228f  addon-fit.LICENSE
4df3789fa7bff5d545ba38462a8cd2f7460ba971021bce3f81c2870f937a201e  addon-fit.js
b569f629d00f2626a8100df2a1798210535621e42164dfd426a6fe5aac7b0ccd  xterm.LICENSE
854a7c0fb70e8b1a083c16797ab827299fb18744f5ad34f227b48337e33293c6  xterm.css
98d0973151aff2991d335b1adbbdac2e14da26341abe329d677d4c0034402bdf  xterm.js
```
