#!/usr/bin/env node
import { GetObjectCommand, S3Client } from "@aws-sdk/client-s3";

const bucket = process.env.DOCS_RUNTIME_DATA_BUCKET ?? "docs-runtime-data";
const aliasKey = process.env.DOCS_RUNTIME_PRODUCTION_ALIAS_KEY ?? "aliases/production-runtime.json";
const output = process.env.GITHUB_OUTPUT;
const s3Client = createS3Client();

let alias;
try {
  const response = await s3Client.send(
    new GetObjectCommand({
      Bucket: bucket,
      Key: aliasKey,
    }),
  );

  if (!response.Body) {
    throw new Error(`Runtime alias has no body: r2://${bucket}/${aliasKey}`);
  }

  const text = await response.Body.transformToString();
  alias = JSON.parse(text);
} catch (error) {
  const code = error && typeof error === "object" ? error.Code ?? error.name : undefined;
  const status = error && typeof error === "object" ? error.$metadata?.httpStatusCode : undefined;
  if (code !== "NoSuchKey" && status !== 404) {
    throw error;
  }

  alias = {
    release: "unpublished",
    releaseId: "unpublished",
    missing: true,
  };
  console.warn(`Runtime alias does not exist yet: r2://${bucket}/${aliasKey}. Continuing with runtime_release=unpublished.`);
}

if (!alias.release || typeof alias.release !== "string") {
  throw new Error(`Runtime alias is missing release: r2://${bucket}/${aliasKey}`);
}

console.log(`Using production runtime ${alias.release} from r2://${bucket}/${aliasKey}`);

if (output) {
  await import("node:fs/promises").then(({ appendFile }) =>
    appendFile(
      output,
      [
        `runtime_release=${alias.release}`,
        `runtime_release_id=${alias.releaseId ?? alias.release}`,
        `runtime_alias_key=${aliasKey}`,
        `runtime_bucket=${bucket}`,
        `runtime_alias_missing=${alias.missing ? "true" : "false"}`,
      ].join("\n") + "\n",
    ),
  );
}

function createS3Client() {
  const accessKeyId = process.env.R2_ACCESS_KEY_ID ?? process.env.R2_ASSETS_ACCESS_KEY_ID;
  const secretAccessKey = process.env.R2_SECRET_ACCESS_KEY ?? process.env.R2_ASSETS_SECRET_ACCESS_KEY;
  const accountId = process.env.CLOUDFLARE_ACCOUNT_ID;
  const endpoint = process.env.R2_ENDPOINT ?? (accountId ? `https://${accountId}.r2.cloudflarestorage.com` : undefined);

  if (!accessKeyId || !secretAccessKey || !endpoint) {
    console.error("Reading the runtime alias requires R2_ACCESS_KEY_ID/R2_SECRET_ACCESS_KEY and R2_ENDPOINT, or CLOUDFLARE_ACCOUNT_ID to derive the endpoint.");
    process.exit(1);
  }

  return new S3Client({
    region: "auto",
    endpoint,
    forcePathStyle: true,
    requestChecksumCalculation: "WHEN_REQUIRED",
    responseChecksumValidation: "WHEN_REQUIRED",
    credentials: {
      accessKeyId,
      secretAccessKey,
    },
  });
}
