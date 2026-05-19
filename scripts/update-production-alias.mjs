#!/usr/bin/env node
import { PutObjectCommand, S3Client } from "@aws-sdk/client-s3";

const bucket = requiredEnv("DOCS_CONTENT_BUCKET");
const releaseId = requiredEnv("CONTENT_RELEASE_ID");
const aliasKey = process.env.DOCS_PRODUCTION_ALIAS_KEY ?? "aliases/production.json";
const s3Client = createS3Client();

const alias = {
  release: `releases/${releaseId}`,
  releaseId,
  updatedAt: new Date().toISOString(),
  source: process.env.GITHUB_REF ?? "local",
  sha: process.env.GITHUB_SHA ?? releaseId,
};

await s3Client.send(
  new PutObjectCommand({
    Bucket: bucket,
    Key: aliasKey,
    Body: JSON.stringify(alias, null, 2) + "\n",
    ContentType: "application/json; charset=utf-8",
  }),
);

console.log(`Updated r2://${bucket}/${aliasKey} -> ${alias.release}`);

function createS3Client() {
  const accessKeyId = process.env.R2_ACCESS_KEY_ID ?? process.env.R2_ASSETS_ACCESS_KEY_ID;
  const secretAccessKey = process.env.R2_SECRET_ACCESS_KEY ?? process.env.R2_ASSETS_SECRET_ACCESS_KEY;
  const accountId = process.env.CLOUDFLARE_ACCOUNT_ID;
  const endpoint = process.env.R2_ENDPOINT ?? (accountId ? `https://${accountId}.r2.cloudflarestorage.com` : undefined);

  if (!accessKeyId || !secretAccessKey || !endpoint) {
    console.error("Updating production alias requires R2_ACCESS_KEY_ID/R2_SECRET_ACCESS_KEY and R2_ENDPOINT, or CLOUDFLARE_ACCOUNT_ID to derive the endpoint.");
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

function requiredEnv(name) {
  const value = process.env[name];
  if (!value) {
    console.error(`Missing required environment variable: ${name}`);
    process.exit(1);
  }
  return value;
}
