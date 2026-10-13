#!/usr/bin/env node
// Rebuilds product-catalog.json from the Luxonis product database (Google Sheet)
// and uploads it to R2. Ported from the old docs repo task
// (src/server/tasks/product-catalog.ts). The docs build fetches the result from
// https://docs-assets.luxonis.com/product-catalog.json at bundle time.
import { PutObjectCommand, S3Client } from "@aws-sdk/client-s3";
import { JWT } from "google-auth-library";
import { GoogleSpreadsheet } from "google-spreadsheet";

const bucket = process.env.DOCS_ASSETS_BUCKET ?? "docs-assets";
const dryRun = process.env.DRY_RUN === "true";

// https://docs.google.com/spreadsheets/d/10E2V1Di6QByx-1RaXrfumk7kdZ_nvTlmMeeoumW3bnM/edit#gid=0
const SHEET_ID =
  process.env.PRODUCT_CATALOG_SHEET_ID ?? "10E2V1Di6QByx-1RaXrfumk7kdZ_nvTlmMeeoumW3bnM";

const shutters = ["rolling", "global", "unknown"];
const peripheralTypes = ["dot projector", "unknown"];
const sensorSupportLevels = ["none", "partial", "full"];

function env(...names) {
  for (const name of names) {
    if (process.env[name]) return process.env[name];
  }
  return undefined;
}

function buildR2Client() {
  const endpoint = env("R2_ENDPOINT");
  const accessKeyId = env("R2_ASSETS_ACCESS_KEY_ID", "R2_ACCESS_KEY_ID");
  const secretAccessKey = env("R2_ASSETS_SECRET_ACCESS_KEY", "R2_SECRET_ACCESS_KEY");

  if (!endpoint || !accessKeyId || !secretAccessKey) {
    throw new Error("R2_ENDPOINT and R2 asset credentials are required");
  }

  return new S3Client({
    region: "auto",
    endpoint,
    credentials: { accessKeyId, secretAccessKey },
  });
}

const normalizeString = (str) => (typeof str === "string" ? str : "").trim();

const cleanOrNull = (str) =>
  str !== undefined && str !== null && String(str).length > 0 ? String(str).trim() || null : null;

const compareStrings = (a, b) =>
  normalizeString(a).toLowerCase() === normalizeString(b).toLowerCase();

const normalizeShutter = (str) => {
  const shutter = normalizeString(str);
  return shutters.includes(shutter) ? shutter : "unknown";
};

const normalizePeripheralType = (str) => {
  const type = normalizeString(str);
  return peripheralTypes.includes(type) ? type : "unknown";
};

const sensorTypeLabels = {
  tof: "ToF",
  itof: "ToF",
};

const normalizeSensorType = (str) => {
  const type = normalizeString(str).toLowerCase();
  return sensorTypeLabels[type] ?? type;
};

// Explicit support level from the sheet ('none' | 'partial' | 'full'); undefined
// when the cell is empty/unknown so the docs UI falls back to inferring support
// from the presence of resolutions (see sensorSupportIcon in the runtime).
const parseSupportLevel = (str) => {
  const value = normalizeString(str).toLowerCase();
  return sensorSupportLevels.includes(value) ? value : undefined;
};

const normalizeCategory = (category) => {
  switch (normalizeString(category)) {
    case "OAK Camera":
    case "OAK4 Camera":
      return "oak_camera";
    case "OAK Modular":
      return "oak_ffc";
    case "OAK IoT":
      return "oak_iot";
    case "OAK Module":
      return "oak_module";
    case "SOM":
      return "som";
    default:
      return "other";
  }
};

const normalizeSupport = (support) => {
  switch (normalizeString(support)) {
    case "Active":
      return "active";
    case "Community":
      return "community";
    case "Early Access":
      return "early_access";
    default:
      return null;
  }
};

const remapConnection = (sheetConnection) => {
  switch (normalizeString(sheetConnection)) {
    case "USB":
      return "usb";
    case "Ethernet":
      return "eth_poe";
    case "Ethernet2.5G":
      return "eth_poe_2.5";
    default:
      return "unknown";
  }
};

const parseImageFrom = (data) => {
  if (typeof data !== "string") return null;
  if (data.startsWith("//")) {
    const qualities = data.split(", ");
    return qualities.reduce((acc, quality) => {
      const [uri, w] = quality.split(" ");
      acc[w] = `https:${uri}`;
      return acc;
    }, {});
  }
  if (data.startsWith("https://") || data.startsWith("http://")) {
    return { "1x": data };
  }
  return null;
};

const numericField = (key, value) => {
  const trimmed = normalizeString(value);
  if (trimmed.length === 0) return {};

  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? { [key]: parsed } : {};
};

const parseDrivers = (drivers) => {
  if (!drivers) return undefined;

  const entries = String(drivers)
    .trim()
    .split("\n")
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0)
    .reduce((acc, entry) => {
      const [key, value] = entry.split("=");
      const name = normalizeString(key);
      return name.length > 0 ? Object.assign(acc, numericField(name, value)) : acc;
    }, {});

  return Object.keys(entries).length > 0 ? entries : undefined;
};

const parseResolutions = (resolutions) => {
  if (!resolutions) return undefined;
  return String(resolutions)
    .trim()
    .split("\n")
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0)
    .map((entry) => {
      const [name, resolution, maxFps, mipiLanes, mode] = entry.split(",");
      return {
        name: normalizeString(name),
        resolution: normalizeString(resolution),
        ...numericField("maxFps", maxFps),
        ...numericField("mipiLanes", mipiLanes),
        mode: normalizeString(mode),
      };
    });
};

function buildSensors(sensorsRows) {
  return sensorsRows
    .map((it) => {
      const rvc2Support = parseSupportLevel(it.get("RVC2 support"));
      const rvc4Support = parseSupportLevel(it.get("RVC4 support"));
      return {
        name: normalizeString(it.get("Sensor name")),
        shutter: normalizeShutter(it.get("Shutter")),
        size: normalizeString(it.get("Sensor size")),
        pixelSize: Number(it.get("Pixel size")),
        type: normalizeSensorType(it.get("Type")),
        rvc2Resolutions: parseResolutions(it.get("RVC2 resolutions")),
        rvc2Drivers: parseDrivers(it.get("RVC2 driver")),
        rvc4Resolutions: parseResolutions(it.get("RVC4 resolutions")),
        ...(rvc2Support ? { rvc2Support } : {}),
        ...(rvc4Support ? { rvc4Support } : {}),
      };
    })
    .reduce((acc, sensor) => {
      const existing = acc[sensor.name];
      if (existing) console.log(`Merging duplicate sensor rows for ${sensor.name}`);
      return Object.assign(acc, {
        [sensor.name]: existing ? mergeSensors(existing, sensor) : sensor,
      });
    }, {});
}

// Several sheet rows may describe one sensor (e.g. OG05B10 ships as mono and
// color). They render as a single sensor: types are joined ("mono / color"),
// resolutions and drivers are unioned, and the first non-empty value wins elsewhere.
function mergeSensors(a, b) {
  const types = [...new Set([...a.type.split(" / "), b.type].filter(Boolean))];
  const rvc2Support = higherSupportLevel(a.rvc2Support, b.rvc2Support);
  const rvc4Support = higherSupportLevel(a.rvc4Support, b.rvc4Support);
  return {
    name: a.name,
    shutter: a.shutter !== "unknown" ? a.shutter : b.shutter,
    size: a.size || b.size,
    pixelSize: a.pixelSize > 0 ? a.pixelSize : b.pixelSize,
    type: types.join(" / "),
    rvc2Resolutions: mergeResolutions(a.rvc2Resolutions, b.rvc2Resolutions),
    rvc2Drivers: a.rvc2Drivers || b.rvc2Drivers ? { ...b.rvc2Drivers, ...a.rvc2Drivers } : undefined,
    rvc4Resolutions: mergeResolutions(a.rvc4Resolutions, b.rvc4Resolutions),
    ...(rvc2Support ? { rvc2Support } : {}),
    ...(rvc4Support ? { rvc4Support } : {}),
  };
}

function mergeResolutions(a, b) {
  if (!a || !b) return a ?? b;
  const key = (res) => `${res.name}|${res.resolution}`;
  const seen = new Set(a.map(key));
  return [...a, ...b.filter((res) => !seen.has(key(res)))];
}

function higherSupportLevel(a, b) {
  return sensorSupportLevels.indexOf(a) >= sensorSupportLevels.indexOf(b) ? a : b;
}

function buildCcms(ccmsRows, sensors) {
  return ccmsRows
    .map((it) => {
      const sensorName = normalizeString(it.get("Sensor name"));
      const sensorData = sensors[sensorName];
      return {
        name: normalizeString(it.get("CCM name")),
        sensor: { name: sensorName, size: sensorData?.size },
        supportedResolutions: (
          sensorData?.rvc2Resolutions ||
          sensorData?.rvc4Resolutions ||
          []
        ).map((res) => `${res.resolution}@${res.maxFps}`),
        dfov: Number(it.get("DFOV")),
        hfov: Number(it.get("HFOV")),
        vfov: Number(it.get("VFOV")),
        shutter: sensorData?.shutter,
        focus: compareStrings(it.get("Focus type"), "AF") ? "auto" : "fixed",
        color: compareStrings(sensorData?.type, "color"),
        fpcType: normalizeString(it.get("Type of FPC")) || null,
        filterType: normalizeString(it.get("Filter type/note")) || null,
        fNumber: normalizeString(it.get("F-number")),
        efl: normalizeString(it.get("EFL[mm]")),
      };
    })
    .reduce((acc, ccm) => Object.assign(acc, { [ccm.name]: ccm }), {});
}

function buildProducts(productsRows, ccms) {
  const products = {};

  for (const it of productsRows.filter((row) => row.get("Public Docs") !== "No")) {
    const daiHwRepoFolderName = cleanOrNull(it.get("Folder name"));
    const productName = cleanOrNull(it.get("Product name")) ?? "Unknown";

    const dotProjector = !compareStrings(it.get("DOT projector"), "No");
    const connectors =
      cleanOrNull(it.get("Connectors"))
        ?.split(",")
        .map((m) => m.trim()) ?? [];
    const rvc = it.get("RVC generation") ? Number(it.get("RVC generation")) : 0;
    const weight = it.get("Weight") ? Number(it.get("Weight")) : null;
    const stereoBaseline = it.get("Stereo baseline") ? Number(it.get("Stereo baseline")) : null;
    const productDiagramUrl = it.get("Product diagram URL") ?? null;
    const keyFeatures =
      (it.get("Key Features") ?? null)
        ?.split("\n")
        .map((feature) => feature.trim().replace(/^'/, "")) ?? [];
    const dimensions = it.get("Dimensions") ?? null;
    const statusLED = compareStrings(it.get("Status LED"), "Yes");
    const mount = (it.get("Mount") ?? null)?.split("\n").map((item) => item.trim()) ?? [];
    const unboxingVideoLink = it.get("Unboxing Video Link") ?? null;
    const packageIncludes =
      (it.get("Package Includes") ?? null)?.split("\n").map((item) => item.trim()) ?? [];
    const includedFiles =
      (it.get("Included Files") ?? null)?.split("\n").map((file) => file.trim()) ?? [];
    const ipRating = it.get("IP Rating") ?? null;
    const includedFilesCell = it.get("Included Files") ?? "";
    const datasheetUrl =
      includedFilesCell
        .split("\n")
        .map((line) => line.trim())
        .find((line) => line.startsWith("Datasheet="))
        ?.split("=")[1] ?? null;

    const variantRows = productsRows.filter(
      (row) => cleanOrNull(row.get("Product name")) === productName,
    );
    const hasWideFov = variantRows.some((row) => compareStrings(row.get("Wide"), "Yes"));

    const productData = products[productName] ?? {
      name: productName,
      variants: [],
      images: { main: parseImageFrom(it.get("Image filename")) },
      description: cleanOrNull(it.get("Description")),
      group: cleanOrNull(it.get("Group")),
      category: normalizeCategory(cleanOrNull(it.get("Category"))),
      support: normalizeSupport(cleanOrNull(it.get("Support"))),
      rvc,
      boardName: cleanOrNull(it.get("Board name")),
      connectors,
      daiHwRepoFolderName,
      datasheetUrl,
      modelsUrl: `https://github.com/luxonis/oak-hardware/blob/master/${normalizeString(daiHwRepoFolderName)}/3D_Models/`,
      features: {
        depth: compareStrings(it.get("Depth support"), "Yes"),
        connection: (cleanOrNull(it.get("Connection"))?.split(",") ?? []).map((c) =>
          remapConnection(c.trim()),
        ),
        dotProjector,
        infrared: compareStrings(it.get("IR"), "Yes"),
        vibrationTested: compareStrings(it.get("Vibration tested"), "Yes"),
        wideFov: hasWideFov,
        agentPreinstalled: rvc >= 3,
        linuxOnboard: compareStrings(it.get("Linux onboard"), "Yes"),
        isToF: false,
      },
      dotProjectorId: dotProjector ? cleanOrNull(it.get("DOT projector")) : null,
      weight,
      stereoBaseline,
      productDiagramUrl,
      keyFeatures,
      dimensions,
      statusLED,
      mount,
      unboxingVideoLink,
      packageIncludes,
      includedFiles,
      ipRating,
    };

    const variant = cleanOrNull(it.get("Product variant"));
    if (variant) {
      productData.variants.push({
        name: variant,
        userFriendlyName: cleanOrNull(it.get("Variant name")),
        sku: cleanOrNull(it.get("SKU")),
        storeUrl: cleanOrNull(it.get("Store URL")),
        ccms: [
          ...(it.get("CCM 1") ? [it.get("CCM 1")] : []),
          ...(it.get("CCM2") ? [it.get("CCM2")] : []),
          ...(it.get("CCM3") ? [it.get("CCM3")] : []),
          ...(it.get("CCM4") ? [it.get("CCM4")] : []),
          ...(it.get("CCM5") ? [it.get("CCM5")] : []),
        ],
        imu: normalizeString(it.get("IMU")),
        tags: (cleanOrNull(it.get("Tags"))?.split(",") ?? []).map((t) => t.trim()),
      });
    }

    if (productData.variants.some((v) => v.ccms?.includes("TOF33D"))) {
      productData.features.isToF = true;
    }

    productData.features.shutterType = (() => {
      const allCcmNames = productData.variants.flatMap((v) => v.ccms ?? []);
      let hasRolling = false;
      for (const ccmName of allCcmNames) {
        const ccm = ccms[ccmName];
        if (!ccm || !ccm.shutter) continue;
        const shutter = String(ccm.shutter).toLowerCase();
        if (shutter === "global") return "global";
        if (shutter === "rolling") hasRolling = true;
      }
      return hasRolling ? "rolling" : null;
    })();

    products[productName] = productData;
  }

  return products;
}

function buildPeripherals(peripheralsRows) {
  return peripheralsRows
    .map((it) => ({
      name: normalizeString(it.get("Name")),
      id: normalizeString(it.get("Identifier")),
      type: normalizePeripheralType(it.get("Type")),
      attributes: (cleanOrNull(it.get("Attributes"))?.split("\n") ?? []).reduce((acc, attr) => {
        const firstEquals = attr.indexOf("=");
        acc[attr.substring(0, firstEquals)] = attr.substring(firstEquals + 1);
        return acc;
      }, {}),
    }))
    .reduce((acc, per) => Object.assign(acc, { [per.id]: per }), {});
}

async function main() {
  const googleServiceAccountEmail = env("GOOGLE_SERVICE_ACCOUNT_EMAIL");
  let googlePrivateKey = env("GOOGLE_PRIVATE_KEY");
  if (googlePrivateKey) {
    googlePrivateKey = googlePrivateKey.split(String.raw`\n`).join("\n");
  }

  if (!googleServiceAccountEmail || !googlePrivateKey) {
    throw new Error(
      "GOOGLE_SERVICE_ACCOUNT_EMAIL and GOOGLE_PRIVATE_KEY are required to read the product database",
    );
  }

  const serviceAccountAuth = new JWT({
    email: googleServiceAccountEmail,
    key: googlePrivateKey,
    scopes: ["https://www.googleapis.com/auth/spreadsheets.readonly"],
  });

  const doc = new GoogleSpreadsheet(SHEET_ID, serviceAccountAuth);
  await doc.loadInfo();

  const sensors = buildSensors(await doc.sheetsByIndex[4].getRows());
  const ccms = buildCcms(await doc.sheetsByIndex[1].getRows(), sensors);
  const products = buildProducts(await doc.sheetsByIndex[0].getRows(), ccms);
  const peripherals = buildPeripherals(await doc.sheetsByIndex[2].getRows());

  const catalog = {
    products: Object.values(products),
    ccms,
    peripherals,
    sensors,
    sourceUrl: `https://docs.google.com/spreadsheets/d/${SHEET_ID}`,
  };

  console.log(
    `Built product catalog: ${catalog.products.length} products, ${Object.keys(ccms).length} CCMs, ` +
      `${Object.keys(sensors).length} sensors, ${Object.keys(peripherals).length} peripherals`,
  );

  if (dryRun) {
    console.log("(dry run) skipping R2 upload");
    return;
  }

  const body = JSON.stringify(catalog);
  const client = buildR2Client();
  for (const key of ["product-catalog.json", "product-catalog-snapshot.json"]) {
    await client.send(
      new PutObjectCommand({
        Bucket: bucket,
        Key: key,
        Body: body,
        ContentType: "application/json; charset=utf-8",
      }),
    );
    console.log(`Uploaded ${key} to ${bucket}`);
  }
}

await main();
