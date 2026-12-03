import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import { AdditiveAnimationBlendMode, type Object3D, type Quaternion } from "three";
import { describe, expect, it } from "vitest";

import { GltfModelLoader } from "../loaders/GltfModelLoader";

import type { CueAudioSink, CueVoice } from "./ClipPlayer";
import type { AudioCue } from "./clipMeta";
import { SWALLOW_MODEL, SWALLOW_SONG, loadSwallow, swallowSongClip } from "./swallow";

// vitest runs from frontend/ (jsdom's import.meta.url is not a file: URL)
const GLB = path.resolve(process.cwd(), "public/models/swallow.glb");
const WAV = path.resolve(process.cwd(), "public/audio/birds/swallow/song-01.wav");
const DT = 1 / 30;

/** jsdom 解不了贴图:去掉图片/纹理引用,几何、蒙皮和动画原样保留。 */
function withoutTextures(file: Buffer): ArrayBuffer {
  const jsonLen = file.readUInt32LE(12);
  const json = JSON.parse(file.subarray(20, 20 + jsonLen).toString("utf8")) as Record<string, unknown>;
  const drop = (node: unknown): void => {
    if (!node || typeof node !== "object") return;
    const rec = node as Record<string, unknown>;
    for (const key of Object.keys(rec)) {
      if (key.endsWith("Texture")) delete rec[key];
      else drop(rec[key]);
    }
  };
  drop(json.materials);
  delete json.images;
  delete json.textures;
  delete json.samplers;
  const text = Buffer.from(JSON.stringify(json), "utf8");
  const chunk = Buffer.concat([text, Buffer.alloc((4 - (text.length % 4)) % 4, 0x20)]);
  const bin = file.subarray(20 + jsonLen);
  const head = Buffer.alloc(20);
  head.writeUInt32LE(0x46546c67, 0);
  head.writeUInt32LE(2, 4);
  head.writeUInt32LE(20 + chunk.length + bin.length, 8);
  head.writeUInt32LE(chunk.length, 12);
  head.writeUInt32LE(0x4e4f534a, 16);
  const out = Buffer.concat([head, chunk, bin]);
  // copy into this realm's ArrayBuffer: Node's Buffer memory fails jsdom's `instanceof ArrayBuffer`
  const ab = new ArrayBuffer(out.byteLength);
  new Uint8Array(ab).set(out);
  return ab;
}

function wavSeconds(file: Buffer): number {
  const channels = file.readUInt16LE(22);
  const rate = file.readUInt32LE(24);
  const bits = file.readUInt16LE(34);
  let at = 12;
  while (at + 8 <= file.length) {
    const id = file.toString("ascii", at, at + 4);
    const size = file.readUInt32LE(at + 4);
    if (id === "data") return size / (rate * channels * (bits / 8));
    at += 8 + size + (size % 2);
  }
  return 0;
}

class RecordingSink implements CueAudioSink {
  readonly starts: { cue: AudioCue; offset: number; at: number }[] = [];
  private readonly live: { voice: CueVoice & { stopped: boolean }; pos: number; len: number }[] = [];
  clock = 0;

  start(cue: AudioCue, offset: number): CueVoice | null {
    const entry = { pos: offset, len: cue.duration ?? 10, voice: null as unknown as CueVoice & { stopped: boolean } };
    entry.voice = {
      stopped: false,
      stop() {
        this.stopped = true;
      },
      position: () => (entry.voice.stopped || entry.pos >= entry.len ? null : entry.pos),
    };
    this.live.push(entry);
    this.starts.push({ cue, offset, at: this.clock });
    return entry.voice;
  }

  tick(dt: number): void {
    this.clock += dt;
    for (const e of this.live) if (!e.voice.stopped) e.pos += dt;
  }

  get playing(): number {
    return this.live.filter((e) => e.voice.position() !== null).length;
  }
}

function bone(root: Object3D, name: string): Object3D {
  const found = root.getObjectByName(name);
  if (!found) throw new Error(`bone ${name} not found`);
  return found;
}

async function load(sink: RecordingSink) {
  const loader = new GltfModelLoader({ dracoDecoderPath: null, ktx2TranscoderPath: null, meshopt: false });
  return loadSwallow(loader, { src: withoutTextures(readFileSync(GLB)), load: { format: "glb" }, audio: sink });
}

// Rebuilt with `npm run art:swallow`. Absent until that pipeline has been run.
describe.skipIf(!existsSync(GLB))("swallow.glb", () => {
  it(
    "loads through the project's glTF loader with all three clips, the song cue and the song file",
    async () => {
      const sink = new RecordingSink();
      const loader = new GltfModelLoader({ dracoDecoderPath: null, ktx2TranscoderPath: null, meshopt: false });
      const { model, player } = await loadSwallow(loader, {
        src: withoutTextures(readFileSync(GLB)),
        load: { format: "glb" },
        audio: sink,
      });

      expect(player.names).toEqual(expect.arrayContaining([...SWALLOW_MODEL.clips]));
      // each clip is as long as its own action: Sing fits the recording, Fly whole 7.5 Hz wingbeats,
      // CollectMud one gathering cycle
      expect(player.duration("Sing")).toBeCloseTo(7.5, 2);
      expect(player.duration("Fly")).toBeCloseTo(6.0, 2);
      expect(player.duration("CollectMud")).toBeCloseTo(7.0, 2);
      expect(new Set(SWALLOW_MODEL.clips.map((c) => player.duration(c).toFixed(2))).size).toBe(3);
      const beats = player.duration("Fly") * 7.5;
      expect(Math.abs(beats - Math.round(beats))).toBeLessThan(1e-3);

      const sing = player.meta("Sing");
      for (const name of SWALLOW_MODEL.clips) expect(player.meta(name)?.loop).toBe(true);
      expect(player.meta("Fly")?.cues).toHaveLength(0);
      expect(player.meta("CollectMud")?.cues).toHaveLength(0);
      const cue = sing?.cues[0];
      expect(cue?.src).toBe(SWALLOW_SONG.src);
      expect(sing?.audio?.xcId).toBe(SWALLOW_SONG.xcId);
      expect(sing?.audio?.recordist).toBe(SWALLOW_SONG.recordist);
      const songStart = sing?.markers.songStart ?? NaN;
      const songEnd = sing?.markers.songEnd ?? NaN;
      expect(cue?.at).toBeLessThan(songStart);
      expect(songEnd).toBeGreaterThan(songStart + 5);
      // the whole recording fits in the loop, with under a second of settling after it
      const audioEnd = (cue?.at ?? 0) + (cue?.duration ?? 0);
      expect(audioEnd).toBeLessThanOrEqual(player.duration("Sing"));
      expect(player.duration("Sing") - audioEnd).toBeLessThan(1.0);

      expect(existsSync(WAV)).toBe(true);
      expect(wavSeconds(readFileSync(WAV))).toBeCloseTo(cue?.duration ?? 0, 2);

      const jaw = bone(model.object, "jaw");
      player.command("idle");
      expect(player.current).toBe("Sing");
      const restJaw = jaw.quaternion.clone();
      let widest = 0;
      let widestAt = 0;
      while (player.time < songEnd && sink.clock < 10) {
        player.update(DT);
        sink.tick(DT);
        const open = jaw.quaternion.angleTo(restJaw);
        if (open > widest) {
          widest = open;
          widestAt = player.time;
        }
      }
      expect(sink.starts).toHaveLength(1);
      expect(sink.starts[0]!.offset).toBeLessThan(DT + 1e-6);
      expect(sink.starts[0]!.at).toBeCloseTo(cue?.at ?? 0, 1);
      expect(widest).toBeGreaterThan((15 * Math.PI) / 180);
      expect(widestAt).toBeGreaterThan(songStart);

      // CollectMud: the pellet is scaled away at the start and in the bill by the second scoop
      const mud = bone(model.object, "mud");
      player.command("CollectMud");
      player.update(0);
      expect(mud.scale.x).toBeLessThan(0.05);
      const scoop2 = player.meta("CollectMud")?.markers.scoop2 ?? NaN;
      while (player.time < scoop2 + 0.3) player.update(DT);
      expect(mud.scale.x).toBeGreaterThan(0.5);
      expect(sink.playing).toBe(0);

      player.command("Fly");
      expect(player.current).toBe("Fly");
      expect(sink.playing).toBe(0);
      player.dispose();
      model.dispose();
    },
    60_000,
  );

  it(
    "exports exactly the three clips, and the song layer is additive and keys only the bill, jaw and throat",
    async () => {
      const { model, player, song } = await load(new RecordingSink());
      expect([...player.names].sort()).toEqual(["CollectMud", "Fly", "Sing"]);
      expect(model.animations).toHaveLength(3);
      const layer = swallowSongClip(model.animations);
      expect(layer?.blendMode).toBe(AdditiveAnimationBlendMode);
      expect(layer?.duration).toBeCloseTo(player.duration("Sing"), 3);
      const bones = new Set(layer?.tracks.map((t) => t.name.split(".")[0]));
      expect([...bones].sort()).toEqual([...SWALLOW_MODEL.songBones].sort());
      expect(song.available).toBe(true);
      song.dispose();
      player.dispose();
      model.dispose();
    },
    60_000,
  );

  it(
    "sings while flying: the bill opens with the song, the voice starts with the layer, the body stays Fly's",
    async () => {
      // references: Fly alone (body) and Sing alone (bill), over one pass of the song (Sing's loop)
      const ref = await load(new RecordingSink());
      const frames = Math.round(ref.player.duration("Sing") / DT) - 1;
      ref.player.play("Fly", { fade: 0 });
      ref.player.update(0);
      const refJaw = bone(ref.model.object, "jaw");
      const restJaw = refJaw.quaternion.clone();
      const refPose: Quaternion[][] = [];
      const watch = ["head", "chest", "hips", "neck1"];
      for (let i = 0; i < frames; i++) {
        ref.player.update(DT);
        refPose.push(watch.map((n) => bone(ref.model.object, n).quaternion.clone()));
      }
      ref.player.play("Sing", { fade: 0 });
      ref.player.update(0);
      const singJaw: number[] = [];
      for (let i = 0; i < frames; i++) {
        ref.player.update(DT);
        singJaw.push(refJaw.quaternion.angleTo(restJaw));
      }
      ref.player.dispose();
      ref.model.dispose();

      const sink = new RecordingSink();
      const { model, player, song } = await load(sink);
      const sing = player.meta("Sing");
      const cue = sing?.cues[0];
      const songStart = sing?.markers.songStart ?? NaN;
      const songEnd = sing?.markers.songEnd ?? NaN;

      expect(song.sing()).toBe(false); // nothing playing yet
      player.play("Fly", { fade: 0 });
      player.update(0);
      expect(song.sing()).toBe(true);
      expect(song.active).toBe(true);
      expect(player.current).toBe("Fly");
      expect(sink.starts).toHaveLength(0); // the cue is a little into the song

      const jaw = bone(model.object, "jaw");
      let widest = 0;
      let widestAt = 0;
      let bodyDrift = 0;
      let billDrift = 0;
      for (let i = 0; i < frames; i++) {
        player.update(DT);
        song.update(DT);
        sink.tick(DT);
        const t = song.time ?? NaN;
        const open = jaw.quaternion.angleTo(restJaw);
        billDrift = Math.max(billDrift, Math.abs(open - singJaw[i]!));
        if (open > widest) {
          widest = open;
          widestAt = t;
        }
        watch.forEach((n, k) => {
          bodyDrift = Math.max(bodyDrift, bone(model.object, n).quaternion.angleTo(refPose[i]![k]!));
        });
        if (t < (cue?.at ?? 0) - 1e-6) expect(jaw.quaternion.angleTo(restJaw)).toBeLessThan((2 * Math.PI) / 180);
      }
      expect(player.current).toBe("Fly");
      expect(sink.starts).toHaveLength(1);
      expect(sink.starts[0]!.cue.src).toBe(SWALLOW_SONG.src);
      expect(sink.starts[0]!.offset).toBeLessThan(DT + 1e-6);
      expect(sink.starts[0]!.at).toBeCloseTo(cue?.at ?? 0, 1);
      expect(widest).toBeGreaterThan((15 * Math.PI) / 180);
      expect(widestAt).toBeGreaterThan(songStart);
      expect(widestAt).toBeLessThan(songEnd);
      // head, neck, chest and hips are Fly's (0.1° covers float32 noise in angleTo; Sing's pose differs by far more)
      expect(bodyDrift).toBeLessThan((0.1 * Math.PI) / 180);
      // ...and the bill is Sing's, frame for frame: it opens and shuts with the notes of the recording
      expect(billDrift).toBeLessThan((0.5 * Math.PI) / 180);

      // the layer loops on Sing's timeline (independent of Fly's shorter loop): the next pass sings again
      let wrapped = false;
      for (let prev = song.time ?? 0; !wrapped || (song.time ?? 0) < songStart + 0.5; ) {
        player.update(DT);
        song.update(DT);
        sink.tick(DT);
        if ((song.time ?? 0) < prev) wrapped = true;
        prev = song.time ?? 0;
      }
      expect(song.singing).toBe(true);
      expect(sink.starts).toHaveLength(2);
      expect(sink.starts[1]!.offset).toBeLessThan(DT + 1e-6);

      // pausing silences the voice; resuming picks it up again in step with the bill
      player.command("pause");
      player.update(DT);
      song.update(DT);
      expect(sink.playing).toBe(0);
      const heldAt = song.time ?? NaN;
      expect(song.active).toBe(true);
      player.command("Fly"); // EntityInspectPanel: the paused clip's name resumes it
      player.update(DT);
      song.update(DT);
      sink.tick(DT);
      expect(song.singing).toBe(true);
      const resumed = sink.starts.at(-1)!;
      expect(resumed.offset).toBeCloseTo(heldAt + DT - (cue?.at ?? 0), 1);

      // the full Sing clip carries its own mouth and song: the layer gives way, sing() refuses over it
      player.command("Sing");
      expect(song.active).toBe(false);
      expect(song.sing()).toBe(false);
      player.dispose();
      model.dispose();
    },
    60_000,
  );

  it(
    "CollectMud plays alone: selecting it stops Fly, the song layer and the song, and nothing sings over it",
    async () => {
      const sink = new RecordingSink();
      const { model, player, song } = await load(sink);
      const songStart = player.meta("Sing")?.markers.songStart ?? NaN;
      player.play("Fly", { fade: 0 });
      player.update(0);
      expect(song.sing()).toBe(true);
      while ((song.time ?? 0) < songStart + 1) {
        player.update(DT);
        song.update(DT);
        sink.tick(DT);
      }
      expect(sink.playing).toBe(1);

      player.command("CollectMud");
      // stopped on selection, before any further frame
      expect(player.current).toBe("CollectMud");
      expect(song.active).toBe(false);
      expect(song.time).toBeNull();
      expect(sink.playing).toBe(0);
      expect(song.sing()).toBe(false);

      const starts = sink.starts.length;
      for (let i = 0; i < 8 / DT; i++) {
        player.update(DT);
        song.update(DT);
        sink.tick(DT);
      }
      expect(sink.starts).toHaveLength(starts);
      expect(sink.playing).toBe(0);
      // Fly has faded out completely: only CollectMud drives the rig
      const action = (name: string) => {
        const clip = model.animations.find((c) => c.name === name);
        return clip ? player.mixer.existingAction(clip) : null;
      };
      expect(action("CollectMud")?.isRunning()).toBe(true);
      expect(action("Fly")?.isRunning() ?? false).toBe(false);
      expect(action("Sing")?.isRunning() ?? false).toBe(false);

      // stopping the player also ends a song layer
      player.play("Fly", { fade: 0 });
      expect(song.sing()).toBe(true);
      player.stop();
      expect(song.active).toBe(false);
      song.dispose();
      player.dispose();
      model.dispose();
    },
    60_000,
  );
});
