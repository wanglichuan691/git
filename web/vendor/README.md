# Chat rendering dependencies

Vendored browser builds are served locally. Package versions and file SHA-256 hashes are recorded in `manifest.json`; upstream licenses are included. Sources are npm registry package tarballs. No npm install scripts are used.

- marked: Markdown parsing (UMD build).
- DOMPurify: sanitization before model output enters the DOM.
- highlight.js: code highlighting (common language build).
- KaTeX: math layout. Only WOFF2 fonts are shipped; the CSS fallback font URLs were removed to match.

Raw model HTML is escaped by the renderer. KaTeX uses `trust: false` and expansion/size limits. Rendering has no CDN requirement.
