import { assertEquals } from "jsr:@std/assert@1";

const conf = JSON.parse(
  await Deno.readTextFile(
    new URL("./src-tauri/tauri.conf.json", import.meta.url),
  ),
);

Deno.test("updater pulls releases from this repository (elzahawy/msx-lookout)", () => {
  assertEquals(conf.plugins.updater.endpoints, [
    "https://github.com/elzahawy/msx-lookout/releases/latest/download/latest.json",
  ]);
});

Deno.test("desktop app serves the same static web client", () => {
  assertEquals(conf.build.frontendDist, "../web");
});
