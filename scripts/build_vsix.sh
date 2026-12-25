#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
canvas="$root/packages/canvas-ui"
extension="$root/vscode-ext"
assets="$extension/media/canvas-ui"
version="$(node -p 'require(process.argv[1]).version' "$extension/package.json")"
name="$(node -p 'require(process.argv[1]).name' "$extension/package.json")"
vsix="out/${name}-${version}.vsix"

canvas_version="$(node -p 'require(process.argv[1]).version' "$canvas/package.json")"
if [[ "$canvas_version" != "$version" ]]; then
  echo "Canvas version $canvas_version does not match extension version $version" >&2
  exit 1
fi

export NPM_CONFIG_CACHE="${NPM_CONFIG_CACHE:-/tmp/npm-cache-soc-composer}"
mkdir -p "$NPM_CONFIG_CACHE"

cd "$canvas"
if [[ ! -x node_modules/.bin/vite ]]; then
  npm ci
fi
npm run build
for file in dist/assets/index.js dist/assets/index.css; do
  if [[ ! -s "$file" ]]; then
    echo "Missing canvas asset: $file" >&2
    exit 1
  fi
done

rm -rf -- "$assets"
mkdir -p "$assets"
cp -R dist/. "$assets/"

cd "$extension"
if [[ ! -x node_modules/.bin/tsc ]]; then
  npm ci
fi
npm run compile
node -e 'if (Object.keys(require("./package.json").dependencies ?? {}).length) {
  throw new Error("Bundle the extension runtime dependencies before packaging with --no-dependencies.");
}'
mkdir -p "$(dirname "$vsix")"
npx --yes @vscode/vsce package --out "$vsix" --no-dependencies </dev/null
