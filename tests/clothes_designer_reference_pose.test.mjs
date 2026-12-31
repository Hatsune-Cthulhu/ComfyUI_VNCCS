import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { createWidgetContext } from "./widget_context.mjs";

const source = name => readFileSync(new URL(`../web/${name}.js`, import.meta.url), "utf8");
const between = (text, start, end) => {
    const offset = text.indexOf(start);
    const limit = text.indexOf(end, offset);
    assert.ok(offset >= 0 && limit > offset, start);
    return text.slice(offset, limit);
};
const guardCode = between(source("vnccs_common"), "export function registerCleanup",
    "// ── DOM Widget Width Sync").replaceAll("export ", "");

// Runs updatePreviewImage with a recording navigator, so the pose it opens on is observable.
const harness = state => {
    const navigation = [];
    const context = createWidgetContext({
        node: {}, console, URLSearchParams,
        api: { fetchApi: () => { throw new Error("preview lookup must not hit the API here"); } },
        els: { previewImg: {}, placeholder: {} },
        state: { character: "Max", costume: "Shelter", costume_info: {}, ...state },
        saveState() {},
        hasSelectedEditableCostume: () => true,
        spritePreviewNavigator: {
            invalidate() {},
            showFallback() {},
            load(character, options) { navigation.push({ character, ...options }); },
        },
    });
    vm.runInContext(`${guardCode}
        const beginPreviewRequest = createRequestGuard(node);
        ${between(source("vnccs_clothes_designer"), "const updatePreviewImage =", "const onPreviewUpdated =")}
        globalThis.update = updatePreviewImage;`, context);
    return { update: context.update, navigation };
};

test("a pinned base pose is what the designer opens on", async () => {
    const h = harness({ costume_info: { reference_pose: 5 }, selected_preview_sprite: null });
    await h.update();
    assert.equal(h.navigation.length, 1);
    assert.equal(h.navigation[0].poseId, 5, "the costume's base pose wins over the default first pose");
});

test("the pose on screen still drives the display when one is selected", async () => {
    const h = harness({
        costume_info: { reference_pose: 5 },
        selected_preview_sprite: { character: "Max", costume: "Shelter", index: 1, pose_id: 2 },
    });
    await h.update();
    assert.equal(h.navigation[0].poseId, 2, "browsing shows pose 2; only generation follows the pin");
    assert.equal(h.navigation[0].index, 1);
});

test("without a pin nothing is forced", async () => {
    const h = harness({ costume_info: {}, selected_preview_sprite: null });
    await h.update();
    assert.equal(h.navigation[0].poseId, null);
});

test("a junk pin is ignored rather than passed to the navigator", async () => {
    for (const junk of [0, -3, "4", 2.5]) {
        const h = harness({ costume_info: { reference_pose: junk }, selected_preview_sprite: null });
        await h.update();
        assert.equal(h.navigation[0].poseId, null, `reference_pose ${JSON.stringify(junk)} should be ignored`);
    }
});
