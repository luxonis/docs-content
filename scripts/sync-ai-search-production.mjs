#!/usr/bin/env node

const accountId = requiredEnv("CLOUDFLARE_ACCOUNT_ID");
const apiToken = process.env.CF_API_TOKEN_SEARCH_EDIT ?? requiredEnv("CLOUDFLARE_API_TOKEN");
const instanceName = process.env.CLOUDFLARE_AI_SEARCH_INSTANCE ?? "luxonis-docs-production";
const releasePrefix = requiredEnv("DOCS_R2_PREFIX").replace(/^\/+|\/+$/g, "");
const apiBase = `https://api.cloudflare.com/client/v4/accounts/${accountId}/ai-search/instances/${encodeURIComponent(instanceName)}`;

const includeItems = [
  `${releasePrefix}/ai-search/en/**/*.md`,
  `/${releasePrefix}/ai-search/en/**/*.md`,
];
const excludeItems = [
  "previews/**",
  "/previews/**",
  "releases/*/docs/zh/**",
  "/releases/*/docs/zh/**",
  `${releasePrefix}/ai-search/metadata.json`,
  `/${releasePrefix}/ai-search/metadata.json`,
];

console.log(`Configuring Cloudflare AI Search instance ${instanceName}`);
console.log(`Include: ${includeItems.join(", ")}`);

const current = await api("GET", apiBase);
const instance = current.result ?? current;

await api("PUT", apiBase, {
  ...pickUpdateFields(instance),
  id: instance.id ?? instanceName,
  type: instance.type ?? "r2",
  source: instance.source ?? process.env.DOCS_CONTENT_BUCKET ?? "docs-content",
  source_params: {
    ...(instance.source_params ?? {}),
    include_items: includeItems,
    exclude_items: excludeItems,
  },
  custom_metadata: [
    { field_name: "route", data_type: "text" },
    { field_name: "lang", data_type: "text" },
    { field_name: "section", data_type: "text" },
    { field_name: "kind", data_type: "text" },
    { field_name: "release_id", data_type: "text" },
  ],
  hybrid_search_enabled: true,
  index_method: { keyword: true, vector: true },
  fusion_method: instance.fusion_method ?? "rrf",
  retrieval_options: {
    ...(instance.retrieval_options ?? {}),
    keyword_match_mode: "or",
  },
});

const job = await api("POST", `${apiBase}/jobs`);
console.log(`Triggered AI Search sync job: ${job.result?.id ?? job.id ?? "unknown"}`);

function pickUpdateFields(instance) {
  const allowed = [
    "ai_gateway_id",
    "ai_search_model",
    "cache",
    "cache_threshold",
    "cache_ttl",
    "chunk_overlap",
    "chunk_size",
    "embedding_model",
    "enable",
    "indexing_options",
    "max_num_results",
    "metadata",
    "reranking",
    "reranking_model",
    "rewrite_model",
    "rewrite_query",
    "score_threshold",
    "sync_interval",
    "token_id",
  ];
  return Object.fromEntries(allowed.filter((key) => instance[key] !== undefined && instance[key] !== null).map((key) => [key, instance[key]]));
}

async function api(method, url, body) {
  const response = await fetch(url, {
    method,
    headers: {
      Authorization: `Bearer ${apiToken}`,
      "Content-Type": "application/json",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

  const text = await response.text();
  const data = text ? JSON.parse(text) : {};
  if (!response.ok || data.success === false) {
    throw new Error(`${method} ${url} failed: ${response.status} ${response.statusText}\n${text}`);
  }
  return data;
}

function requiredEnv(name) {
  const value = process.env[name];
  if (!value) {
    console.error(`Missing required environment variable: ${name}`);
    process.exit(1);
  }
  return value;
}
