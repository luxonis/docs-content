
- `/docs` - main docs. Each folder will have `_data.toml` file, which specifies the docs architecture (child pages)
    - `/docs/`
- `/partials` - partial documentation sections that get inserted/added into actual pages. You can insert it with `{% partial file="hardware/power-consumption" /%}`
- `/src` - React source code (`.ts`, `.tsx` files). Documentation .mdoc pages use react components under the hood, so for anything custom, you can create a new React component and then add it inside .mdoc.