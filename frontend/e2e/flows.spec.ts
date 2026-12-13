// The three end-to-end flows from the build prompt, run in order against the live stack:
//  1. log in, add an employee with 3 photos, see them in the list with 3 faces
//  2. add a simulated camera and see its tile play
//  3. play a clip with that employee and see them in the live feed and in today's attendance
import { expect, request, test, type APIRequestContext, type Page } from "@playwright/test";
import path from "node:path";
import { env, FRONTEND, SIM_PATH } from "./env";

test.describe.configure({ mode: "serial" });

const run = Date.now().toString(36).slice(-5).toUpperCase();
const CODE = `E2E-${run}`;
const NAME = `E2E Person ${run}`;
const CAMERA = `E2E Sim ${run}`;
const PERSON = env("E2E_PERSON", "2");
const PHOTOS = [1, 2, 3].map((i) => path.join(FRONTEND, "e2e", ".fixtures", `person${PERSON}_${i}.jpg`));

let page: Page;
let api: APIRequestContext;
let cameraId = 0;
let employeeId = "";

function rtsp(p: string) {
  const base = env("MEDIAMTX_RTSP", "rtsp://127.0.0.1:8554").replace(/\/$/, "");
  const [scheme, host] = base.split("://");
  // the simulated stream is published with the engine's relay credentials
  return `${scheme}://engine:${encodeURIComponent(env("ENGINE_MEDIA_TOKEN"))}@${host}/${p}`;
}

/** Remove what earlier runs left: E2E employees (their face would make this one a duplicate) and cameras. */
async function cleanup() {
  const emps = await (await api.get(`/api/employees?q=E2E-&page_size=100`)).json();
  for (const e of emps.items ?? []) await api.delete(`/api/employees/${e.id}`);
  const cams = await (await api.get(`/api/cameras?q=E2E%20Sim`)).json();
  for (const c of cams.items ?? []) {
    const r = await api.delete(`/api/cameras/${c.id}`);
    if (!r.ok() && c.enabled) await api.patch(`/api/cameras/${c.id}`, { data: { enabled: false } });
  }
}

test.beforeAll(async ({ browser, baseURL }) => {
  api = await request.newContext({ baseURL });
  const r = await api.post("/api/auth/login", { data: { email: env("E2E_EMAIL"), password: env("E2E_PASSWORD") } });
  expect(r.ok(), "E2E_EMAIL / E2E_PASSWORD must be an admin (python -m app.cli create-admin)").toBeTruthy();
  await cleanup();
  page = await browser.newPage();
});

test.afterAll(async () => {
  await cleanup();
  await page?.close();
  await api?.dispose();
});

test("1. log in, add an employee with 3 photos, see 3 faces in the list", async () => {
  await page.goto("/login");
  await page.getByLabel("Email").fill(env("E2E_EMAIL"));
  await page.getByLabel("Password").fill(env("E2E_PASSWORD"));
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/$/);

  await page.goto("/employees/new");
  await page.locator("#code").fill(CODE);
  await page.locator("#name").fill(NAME);
  await page.getByRole("button", { name: "Save and add faces" }).click();
  await expect(page).toHaveURL(/\/employees\/[0-9a-f-]+\/edit\?step=faces/);
  employeeId = page.url().split("/employees/")[1].split("/")[0];

  await page.getByTestId("face-upload").setInputFiles(PHOTOS);
  await page.getByRole("button", { name: /Check and save 3 photo/ }).click();
  await expect(page.getByTestId("enroll-result")).toContainText("3 photo(s) accepted", { timeout: 60_000 });

  await page.goto(`/employees?q=${encodeURIComponent(CODE)}`);
  const row = page.getByTestId("employee-row").filter({ hasText: CODE });
  await expect(row).toHaveCount(1);
  await expect(row.getByTestId("face-count")).toHaveText("3");
});

test("2. add a simulated camera and see its tile play", async () => {
  await page.goto("/cameras?add=1");
  await page.locator("#cam-name").fill(CAMERA);
  await page.locator("#cam-loc").fill("e2e");
  await page.locator("#cam-main").fill(rtsp(SIM_PATH));
  await page.locator("#cam-sub").fill(rtsp(`${SIM_PATH}_sub`));
  await page.locator("#cam-dir").selectOption("in");
  await page.getByRole("button", { name: "Test connection" }).click();
  await expect(page.getByTestId("camera-test-result")).toContainText("h264", { timeout: 30_000 });
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page).toHaveURL(/\/cameras\/\d+$/);
  cameraId = Number(page.url().split("/").pop());

  const tile = page.getByTestId(`tile-${cameraId}`);
  await expect(tile).toHaveAttribute("data-state", "playing", { timeout: 60_000 });
  // frames are really arriving: the video clock moves
  await expect.poll(() => tile.locator("video").evaluate((v: HTMLVideoElement) => v.currentTime), { timeout: 20_000 }).toBeGreaterThan(1);
});

test("3. the employee walks past: live feed and today's attendance", async () => {
  test.setTimeout(240_000);
  await page.goto("/");
  // the clip shows each person twice a minute; the engine picks the new camera up within seconds
  await expect(page.getByTestId("live-feed")).toContainText(NAME, { timeout: 180_000 });

  await page.goto(`/attendance?q=${encodeURIComponent(CODE)}`);
  const row = page.getByTestId("attendance-row").filter({ hasText: NAME });
  await expect(row).toHaveCount(1, { timeout: 15_000 });
  await expect(row).toContainText(/present|late/);

  // and the camera added in flow 2 recognised them too (duplicates count: another camera may have been first)
  await expect.poll(async () => {
    const r = await api.get(`/api/events?camera_id=${cameraId}&employee_id=${employeeId}&include_duplicates=true&page_size=5`);
    return (await r.json()).total ?? 0;
  }, { timeout: 150_000, intervals: [2_000] }).toBeGreaterThan(0);
});
