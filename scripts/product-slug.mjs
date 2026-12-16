// URL slug of a product page: `OAK 4 D` -> `oak-4-d`. docs-runtime serves product
// pages at /hardware/products/<slug> and 301-redirects other spellings there.
// Must match productSlug() in docs-runtime src/util/url.ts.
export function productSlug(name) {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}
