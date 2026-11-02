import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import {
  applySidebarConfiguration,
  buildSidebarNavigation,
  collectSidebarTitles,
} from "../sidebar-navigation.mjs";

const load = async (file) => JSON.parse(await readFile(new URL(file, import.meta.url), "utf8"));
const navigation = await load("../../dist/content-bundle/navigation.json");
const configuration = await load("../../config/sidebar.json");
const canonical = structuredClone(navigation);
canonical.hardware.sidebarNavigation = undefined;

function visiblePages(children, result = new Map()) {
  for (const node of Object.values(children)) {
    if (node.link.hidden) continue;
    if (node.hasPage) result.set(node.link.id, node.link.path.split("#")[0]);
    visiblePages(node.navigation, result);
  }
  return result;
}

test("every previously visible Platform page remains in the hardware sidebar at the same URL", () => {
  const before = visiblePages(canonical.hardware.navigation.platform.navigation);
  const after = visiblePages(navigation.hardware.sidebarNavigation);
  assert.ok(before.size > 40);
  for (const [id, url] of before) assert.equal(after.get(id), url, `Missing or moved: ${id}`);
  assert.equal(after.has("hardware.platform.rvc.rvc3"), false);
  assert.equal(after.has("hardware.platform.deploy.eol"), false);
  assert.equal(
    after.get("hardware.platform.deploy.oak4-ffc-getting-started"),
    "/hardware/platform/deploy/oak4-ffc-getting-started/",
  );
});

test("section overview pages remain renderable as links, not only present in the data", () => {
  const sidebar = navigation.hardware.sidebarNavigation;
  for (const section of Object.values(sidebar)) {
    if (section.hasPage && section.childrenCount > 0) {
      assert.equal(
        section.hasExplicitItemForIndex,
        true,
        `The renderer would hide the overview link for ${section.link.id}`,
      );
    }
  }
  assert.equal(
    sidebar["hardware.platform.deploy.data-sync"].link.path,
    "/hardware/platform/deploy/data-sync/",
  );
});

test("display grouping does not mutate canonical IDs, paths, labels or visibility", () => {
  const input = structuredClone(canonical);
  applySidebarConfiguration(input, configuration);
  input.hardware.sidebarNavigation = undefined;
  assert.deepEqual(input, canonical);
  assert.equal(canonical.hardware.navigation.platform.link.text, "Platform");
  assert.equal(
    navigation.hardware.sidebarNavigation["getting-started"].link.path,
    "/getting-started/",
  );
});

test("grouping, localized titles and troubleshooting heading shortcuts use existing pages", () => {
  const sidebar = buildSidebarNavigation(configuration.hardware, canonical, {
    "Setup and deployment": "设置和部署",
  });
  const setup = sidebar["sidebar.setup"];
  assert.equal(setup.link.text, "设置和部署");
  assert.equal(setup.hasPage, false);
  const oak4 = setup.navigation["sidebar.setup.oak4"];
  const shortcut = Object.values(oak4.navigation).find(
    (node) => node.link.text === "Troubleshooting",
  );
  assert.ok(shortcut.link.path.endsWith("/#Troubleshooting"));
  assert.equal(
    shortcut.link.id,
    "hardware.platform.deploy.oak4-deployment-guide.oak4-getting-started",
  );
  assert.ok(Object.values(oak4.navigation).some((node) => node.link.text === "Advanced"));
});

test("invalid roots, references, duplicate entries and empty groups fail the build", () => {
  assert.throws(() => applySidebarConfiguration({}, configuration), /unknown root/);
  assert.throws(
    () => buildSidebarNavigation([{ article: "missing" }], canonical),
    /unknown article/,
  );
  assert.throws(
    () => buildSidebarNavigation([{ group: "empty", title: "Empty", children: [] }], canonical),
    /needs children/,
  );
  assert.throws(
    () => buildSidebarNavigation([{ article: "hardware", group: "both" }], canonical),
    /exactly one/,
  );
  assert.throws(
    () => buildSidebarNavigation([{ article: "hardware" }, { article: "hardware" }], canonical),
    /Duplicate/,
  );
});

test("partial translations retain translated inherited children and fall back for missing pages", () => {
  const translated = structuredClone(canonical);
  const imu = translated.hardware.navigation.platform.navigation.sensors.navigation.imu;
  imu.navigation.ak09919 = undefined;
  imu.navigation.bmi270.link.text = "已翻译的 IMU";
  imu.navigation.bmi270.link.path = "/zh/hardware/platform/sensors/imu/bmi270/";
  const result = buildSidebarNavigation(
    [{ article: "hardware.platform.sensors.imu", title: "IMU" }],
    canonical,
    {},
    translated,
  );
  const children = result["hardware.platform.sensors.imu"].navigation;
  assert.equal(children.bmi270.link.text, "已翻译的 IMU");
  assert.equal(children.bmi270.link.path, "/zh/hardware/platform/sensors/imu/bmi270/");
  assert.equal(
    children.ak09919.link.text,
    canonical.hardware.navigation.platform.navigation.sensors.navigation.imu.navigation.ak09919.link
      .text,
  );
  const titles = collectSidebarTitles(configuration);
  assert.ok(titles.includes("Depth and calibration"));
  assert.ok(titles.includes("Advanced"));
  assert.equal(titles.length, new Set(titles).size);
});
