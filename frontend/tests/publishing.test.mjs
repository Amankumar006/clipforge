import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import ts from 'typescript';

const require = createRequire(import.meta.url);

// Compile isolated modules with the project's TypeScript compiler. No server or OAuth.
function load(file, mocks = {}) {
  const source = readFileSync(new URL('../src/' + file, import.meta.url), 'utf8');
  const { outputText } = ts.transpileModule(source, {
    fileName: file,
    compilerOptions: { jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  });
  const exports = {};
  const resolve = (name) => mocks[name] ?? require(name);
  new Function('exports', 'require', outputText)(exports, resolve);
  return exports;
}

const publishing = load('publishing.ts');
const { pollSequentially } = load('poll.ts');

test('local time, midnight, daylight saving gap and emoji lengths', () => {
  process.env.TZ = 'Asia/Kolkata';
  assert.equal(publishing.futureIso('2027-01-01T00:00', 0), '2026-12-31T18:30:00.000Z');
  assert.equal(publishing.futureIso('2027-01-01T00:00', Date.UTC(2027, 0, 1)), null);
  process.env.TZ = 'America/New_York';
  assert.equal(publishing.futureIso('2027-03-14T02:30', 0), null);
  assert.equal(publishing.futureIso('2027-03-14T03:30', 0), '2027-03-14T07:30:00.000Z');
  assert.equal(publishing.mobilePreview('😀'.repeat(40)).truncated, false);
  assert.deepEqual(publishing.normalizeTags('#One, one, हिंदी, 😀,  two  words'), ['One', 'हिंदी', '😀', 'two words']);
});

test('polling recovers once and stops after a permanent outage', async () => {
  let tries = 0;
  const result = await new Promise((resolve, reject) => {
    pollSequentially(async () => {
      if (++tries === 1) throw Error('temporary');
      return 'ready';
    }, (row) => { resolve(row); return false; }, reject, 1);
  });
  assert.equal(result, 'ready');
  tries = 0;
  const lost = await new Promise((resolve) => {
    pollSequentially(async () => { tries++; throw Error('404'); }, () => true, resolve, 1);
  });
  assert.equal(lost, '404');
  assert.equal(tries, 4);
});

test('cancelling ignores in-flight responses', async () => {
  let received = false;
  const cancel = pollSequentially(async () => 1, () => { received = true; return false; }, assert.fail, 1);
  cancel();
  await Promise.resolve();
  assert.equal(received, false);
});

// Exercise component event handlers with stable state and refs across manual renders.
// This harness checks React wiring only. It does not emulate a browser's default actions.
function component(name, props, api = {}) {
  let index;
  const state = [];
  const react = {
    useState(initial) {
      const key = index++;
      if (!(key in state)) state[key] = typeof initial === 'function' ? initial() : initial;
      return [state[key], (next) => {
        state[key] = typeof next === 'function' ? next(state[key]) : next;
      }];
    },
    useRef(value) { return react.useState({ current: value })[0]; },
    useEffect() {},
    useCallback(fn) { return fn; },
    useMemo(fn) { return fn(); },
  };
  const render = load('components/' + name + '.tsx', {
    react, '@/hooks/useLatestRequest': load('hooks/useLatestRequest.ts', { react }),
    '@/publishing': publishing, '@/api': api, './SchedulePicker': { SchedulePicker: () => null },
  })[name];
  function flatten(el) {
    if (Array.isArray(el)) return el.flatMap(flatten);
    return el?.props ? [el, ...flatten(el.props.children)] : [];
  }
  const nodes = () => { index = 0; return flatten(render(props)); };
  const button = (label) => nodes().find((n) => n.type === 'button' &&
    [n, ...flatten(n)].some((part) => [part.props.children].flat().includes(label)));
  return { nodes, button };
}

test('draft fields have no implicit submit and only the explicit click publishes once', async () => {
  const calls = [];
  const drafts = [];
  const pending = [];
  const { nodes, button } = component('ScheduleModal', {
    clip: { title: 'Initial', filename: 'test.mp4', job_id: 'job' },
    channels: [{ id: 'A', title: 'First' }, { id: 'B', title: 'Second' }],
    onSubmit: async (request) => { calls.push(request); }, onClose() {},
  }, {
    generateClipMetadata: (request) => {
      drafts.push(request);
      return new Promise((resolve) => pending.push(resolve));
    },
  });
  const inputs = nodes().filter((n) => n.props.id?.startsWith('pkg-'));
  assert.equal(inputs.length, 3);
  assert.ok(nodes().every((n) => n.type !== 'form' && n.props.type !== 'submit' && !n.props.onSubmit));
  for (const field of inputs) {
    field.props.onChange({ target: { value: 'context' } });
    field.props.onKeyDown?.({ key: 'Enter' });
  }
  assert.equal(calls.length, 0);
  button('Generate draft').props.onClick();
  button('Second').props.onClick();
  pending[0]({ top_titles: [{ text: 'Stale' }], tags: [] });
  await Promise.resolve();
  assert.equal(nodes().find((n) => n.props.id === 'yt-title').props.value, 'Initial');
  button('Generate draft').props.onClick();
  assert.equal(drafts[1].channel_id, 'B');
  assert.equal(drafts[1].profile_key, null);
  pending[1]({ top_titles: [], all_titles: [], warnings: [], tags: [] });
  await Promise.resolve();
  const publish = button('Upload & Schedule');
  assert.equal(publish.props.disabled, false);
  publish.props.onClick();
  publish.props.onClick();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].channel_id, 'B');
  assert.equal(calls[0].privacy_status, 'private');
});

test('a ninth failed upload is actionable, unconfirmed outcomes cannot be retried', () => {
  const uploads = Array.from({ length: 9 }, (_, i) => ({
    upload_id: String(i), status: i === 8 ? 'failed' : 'completed',
  }));
  let retried;
  const { button } = component('UploadQueuePanel', { uploads, onRetry: async (id) => { retried = id; } });
  button('Show all').props.onClick();
  button('Retry').props.onClick();
  assert.equal(retried, '8');
  uploads[8].needs_verification = true;
  assert.equal(button('Retry'), undefined);
});

const studio = load('studio.ts', { './api': { sampleVideo: '/local-sample' } });

test('trim limits, subtitle order, burned captions and time formatting', () => {
  const { clock, initialEdit, sampleTrack, validation } = studio;
  const edit = initialEdit(sampleTrack);
  assert.equal(validation(edit, 6), '');
  assert.equal(clock(59.999, true), '01:00.00');
  assert.ok(validation({ ...edit, start: 5.6 }, 6));
  assert.ok(validation({ ...edit, end: 6.8 }, 6));
  assert.ok(validation({ ...edit, cues: edit.cues.slice().reverse() }, 6));
  assert.deepEqual(initialEdit({ ...sampleTrack, needs_preview: true }).cues, []);
});

test('insertion splits a line without mutating it or overlapping its neighbor', () => {
  const { insertCue, sampleTrack } = studio;
  const rows = sampleTrack.cues;
  assert.equal(insertCue(rows, 0, 6), rows);
  const split = insertCue(rows, 1.23, 6);
  assert.equal(rows[0].end, 2);
  assert.equal(split[0].end, 1.23);
  assert.equal(split[1].start, 1.23);
  assert.equal(split[1].end, 2);
  assert.equal(insertCue(rows.slice(1), 1, 6)[0].end, 2);
});

test('studio undo and redo, a new edit clears redo and only one save runs', async () => {
  let index = 0;
  const state = [];
  const react = {
    useState(initial) {
      const key = index++;
      if (!(key in state)) state[key] = typeof initial === 'function' ? initial() : initial;
      return [state[key], (next) => {
        state[key] = typeof next === 'function' ? next(state[key]) : next;
      }];
    },
    useRef(value) { return react.useState({ current: value })[0]; },
    useEffect() {},
    useCallback(fn) { return fn; },
  };
  const calls = [];
  const { useStudio } = load('hooks/useStudio.ts', {
    react, '@/studio': studio, './useLatestRequest': load('hooks/useLatestRequest.ts', { react }),
    '@/api': {
      readTrack: async () => ({ revision: 'original' }),
      saveEdit: async (_, edit) => { calls.push(edit); return { filename: 'edited.mp4' }; },
    },
  });
  const render = () => { index = 0; return useStudio(studio.sampleClip, () => {}, () => {}); };
  render().change({ start: 1.5 });
  assert.ok(render().dirty);
  render().undo();
  assert.equal(render().edit.start, 0);
  render().undo(true);
  assert.equal(render().edit.start, 1.5);
  render().undo();
  render().change({ end: 4.5 });
  assert.equal(render().canRedo, false);
  await Promise.all([render().run('save'), render().run('save')]);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].revision, 'original');
  assert.equal(calls[0].end, 4.5);
  assert.equal(render().result.filename, 'edited.mp4');
  render().change({ start: 1 });
  assert.equal(render().result, null);
});

test('pause cuts are intersected with trim and retime the animation clock', () => {
  const edit = studio.initialEdit(studio.sampleTrack);
  edit.start = 1.5;
  edit.cuts = [{ start: 1, end: 2 }, { start: 3, end: 4 }];
  assert.equal(studio.exportLength(edit), 3);
  assert.equal(studio.outputTime(edit, 3.8), 1);
  const cue = { start: 3.3, end: 5, text: 'hello' };
  edit.style = { ...edit.style, motion: 'fade' };
  assert.equal(studio.captionMotion(edit, cue, 4).opacity, 0);
  assert.equal(studio.captionMotion(edit, cue, 4.3).opacity, 1);
  edit.style.motion = 'pop';
  assert.equal(studio.captionMotion(edit, cue, 4).transform, 'scale(0.84)');
  assert.equal(studio.captionMotion(edit, cue, 4.3).transform, 'scale(1)');
  edit.cuts = [{ start: 0, end: 5.9 }];
  assert.match(studio.validation(edit, 6), /half a second/);
});

test('place, trim and move B-roll independently from the music track', () => {
  const edit = studio.initialEdit(studio.sampleTrack);
  const asset = { id: 'v1', kind: 'video', duration: 5 };
  const first = studio.addLayer(edit, asset, 'first', 0);
  edit.layers.push(first);
  const second = studio.addLayer(edit, { ...asset, id: 'v2' }, 'second', 1.5);
  edit.layers.push(second);
  assert.deepEqual([first.start, first.end, second.start, second.end], [0, 3, 3, 6]);
  assert.throws(() => studio.addLayer(edit, asset, 'third', 1.5), /free space/);
  const music = studio.addLayer(edit, { id: 'm', kind: 'music', duration: 60 }, 'audio', 0);
  edit.layers.push(music);
  assert.equal(studio.validation(edit, 6), '');
  assert.equal(studio.moveLayer(edit, first, 2, 6).start, 0);
  edit.start = 1;
  edit.cuts = [{ start: 2, end: 2.5 }];
  assert.deepEqual(studio.layerWindow(edit, first), { start: 0, end: 1.5, offset: 1 });
  assert.deepEqual(studio.layerWindow(edit, second), { start: 1.5, end: 4.5, offset: 0 });
  assert.deepEqual(studio.layerWindow(edit, music), { start: 0, end: 4.5, offset: 1 });
  edit.layers[1] = { ...second, start: 2.9 };
  assert.match(studio.validation(edit, 6), /Separate/);
});

test('mix fades are symmetric and presets exclude file references, captions and cut times', () => {
  const { preset } = load('hooks/usePresets.ts', { '@/studio': studio, react: {} });
  const edit = studio.initialEdit(studio.sampleTrack);
  edit.layers.push({ name: 'private.mp4', id: 'private' });
  edit.mix = { source: 85, music: 50, fade: 1 };
  assert.equal(studio.layerVolume(edit.mix, 0, 2), 0);
  assert.equal(studio.layerVolume(edit.mix, 0.5, 2), 0.25);
  assert.equal(studio.layerVolume(edit.mix, 1, 2), 0.5);
  assert.equal(studio.layerVolume(edit.mix, 1.5, 2), 0.25);
  assert.deepEqual(preset('  Travel  ', edit), {
    name: 'Travel', mix: edit.mix, style: { ...edit.style, motion: 'still' },
  });
});
