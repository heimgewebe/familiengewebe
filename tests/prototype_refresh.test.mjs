import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

test("late refresh cannot replace newer state", async () => {
  const calls = [];
  const rendered = [];
  const context = vm.createContext({
    document: {getElementById: () => ({addEventListener() {}})},
    fetch: () => new Promise((resolve, reject) => calls.push({resolve, reject})),
    rendered
  });
  vm.runInContext(readFileSync(new URL("../familiengewebe/static/app.js", import.meta.url), "utf8"), context);
  vm.runInContext("render = items => rendered.push(items);", context);
  const old = vm.runInContext("refresh()", context);
  const newer = vm.runInContext("refresh()", context);
  const reply = items => ({ok:true, json:async()=>({items})});
  calls[1].resolve(reply(["new"]));
  await newer;
  calls[0].resolve(reply(["old"]));
  await old;
  assert.equal(rendered.length,1);
  assert.equal(rendered[0][0],"new");
  const stale = vm.runInContext("refresh()", context);
  const fresh = vm.runInContext("refresh()", context);
  calls[3].resolve(reply(["fresh"]));
  await fresh;
  calls[2].reject(new Error("stale network failure"));
  await stale;
  assert.equal(rendered.at(-1)[0],"fresh");
});
