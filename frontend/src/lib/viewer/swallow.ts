import type { ModelLoadOptions, ModelLoadResult, ModelSource } from "../loaders";

import {
  AdditiveAnimationBlendMode,
  AnimationClip,
  AnimationUtils,
  LoopOnce,
  LoopRepeat,
  type AnimationAction,
} from "three";

import { ClipPlayer, type ClipPlayerEvent, type ClipPlayerOptions, type CueAudioSink, type CueVoice } from "./ClipPlayer";

/**
 * 家燕 glTF,由 frontend/art/swallow 管线从 sources/ 生成(`npm run art:swallow` 重建并校验)。
 *
 * 三个片段各按自身动作定长(30 fps 循环),互不补齐:
 * - Sing(7.5 s,循环):停在树枝梢上环顾、吸气仰头,随真实录音鸣唱(约 5.6 s 的一段呢喃 + 结尾颤音,
 *   在家燕 4–20 s 的典型歌段范围内),嘴与喉随音符开合,唱完后安顿、环顾;录音在 6.91 s 前播完,不会被循环截断;片段 extras 带鸣唱的音频提示,
 *   ClipPlayer 会让歌声与张嘴同步。
 * - Fly(6.0 s,循环):振翅-滑翔交替(每秒 7.5 次振翅,三段振翅共 17 次),长尖翼后掠,
 *   滑翔中先左后右压坡转弯、叉尾展开,双脚收起。
 * - CollectMud(7.0 s,循环):衔泥筑巢 —— 在泥塘边身体前倾、双翅收拢贴背、翼尖交叠在尾上(家燕在地面
 *   不像美洲燕(崖燕)那样举翅振颤),四次啄泥、泥丸在嘴里渐大,最深的两次啄泥时轻抖一下收拢的翅膀保持平衡;
 *   之后衔着泥丸站立环顾,再低头回到泥里。
 *
 * 组合规则:飞行时可以同时鸣唱 —— {@link SwallowSongLayer} 把 Sing 的嘴 / 下颌 / 喉部轨道叠加在 Fly 上,
 * 录音随这一层起播,张嘴与音符的起止和响度同步;CollectMud 是独占片段,不与任何片段或鸣唱层叠加,
 * 切到它时鸣唱层和歌声立即停止。
 */
export const SWALLOW_MODEL = {
  src: "/models/swallow.glb",
  clips: ["Sing", "Fly", "CollectMud"] as const,
  /** Bones the song moves (Sing's mouth layer); the GLB's Fly keys them at rest, so the layer is additive. */
  songBones: ["bill_upper", "jaw", "throat"] as const,
  /** Body clips the song layer may play over. */
  singOver: ["Fly"] as const,
  /** Clips that play alone: no song layer over them. */
  exclusive: ["CollectMud"] as const,
  /** EntityInspectPanel 未指定片段时会请求 "idle",映射到这里。 */
  defaultClip: "Sing",
} as const;

export type SwallowClip = (typeof SWALLOW_MODEL.clips)[number];

/** Sing 里的鸣唱录音(与 GLB extras 一致),署名展示用。 */
export const SWALLOW_SONG = {
  src: "/audio/birds/swallow/song-01.wav",
  xcId: "XC1029134",
  recordist: "Shuangqi Liu",
  license: "http://creativecommons.org/licenses/by-nc-sa/4.0/",
  sourceUrl: "https://data.biodiversitydata.nl/xeno-canto/observation/XC1029134",
  scientific: "Hirundo rustica",
} as const;

type ModelLoaderLike = {
  load(source: ModelSource, options?: ModelLoadOptions): Promise<ModelLoadResult>;
};

export type LoadSwallowOptions = ClipPlayerOptions & {
  /** 默认 SWALLOW_MODEL.src;也可传已下载的二进制(需同时给 load.format = "glb")。 */
  src?: ModelSource;
  load?: ModelLoadOptions;
};

/**
 * 用项目的模型加载器(SceneViewer.loaders / GltfModelLoader)加载家燕并创建片段控制器。
 *
 * @example
 * ```ts
 * const sink = WebAudioCueSink.fromRuntime(audioRuntime);
 * const { model, player, song } = await loadSwallow(viewer.loaders, { audio: sink });
 * viewer.add(model.object);
 * viewer.addUpdatable(player);
 * viewer.addUpdatable(song);               // 在 player 之后
 * player.play("Sing");                     // 枝梢上鸣唱,歌声随片段自动起止
 * player.play("Fly", { fade: 0.4 });       // 切到飞行
 * song.sing();                             // 边飞边唱:嘴随录音开合
 * player.play("CollectMud", { fade: 0.3 }); // 衔泥(独占):鸣唱层与歌声随即停止
 * player.command("pause");                 // 与 EntityInspectPanel.onPlayClip 约定一致
 * ```
 */
export async function loadSwallow(
  loader: ModelLoaderLike,
  options: LoadSwallowOptions = {},
): Promise<{ model: ModelLoadResult; player: ClipPlayer; song: SwallowSongLayer }> {
  const { src, load, ...playerOptions } = options;
  const model = await loader.load(src ?? SWALLOW_MODEL.src, load);
  const player = new ClipPlayer(model.object, model.animations, {
    ...playerOptions,
    aliases: { idle: SWALLOW_MODEL.defaultClip, ...playerOptions.aliases },
  });
  const missing = SWALLOW_MODEL.clips.filter((c) => !player.has(c));
  if (missing.length > 0) {
    player.dispose();
    model.dispose();
    throw new Error(`[swallow] ${model.source} 缺少动画片段: ${missing.join(", ")}`);
  }
  const song = new SwallowSongLayer(player, model.animations, playerOptions.audio ?? null);
  return { model, player, song };
}

const VOICE_FADE = 0.06;
/** Song voice vs mouth layer drift (s) beyond which the voice is restarted at the layer's time. */
const RESYNC = 0.12;

/**
 * Sings over Fly: a mouth layer built at runtime from the Sing clip's bill, jaw and throat tracks, played
 * additively on the player's mixer (Fly keys those bones at rest, so the layer adds the song's gape and throat
 * on top without touching Fly's body, wings or head), with the song recording started at the Sing clip's cue
 * time and kept in step with the layer (pause, resume, loop, drift). It loops over Sing's 7.5 s, independent of Fly's 6 s loop.
 *
 * Exclusivity: only over {@link SWALLOW_MODEL.singOver} clips. Playing CollectMud (or the full Sing clip,
 * which carries its own mouth and song), or stopping the player, stops the layer and its voice at once;
 * sing() refuses while CollectMud plays.
 *
 * Add it to the viewer after the player: `viewer.addUpdatable(player); viewer.addUpdatable(song);`
 */
export class SwallowSongLayer {
  private readonly clip: AnimationClip | null;
  private action: AnimationAction | null = null;
  private voice: CueVoice | null = null;
  /** Loop pass the song voice was started in (it plays once per pass). */
  private startedPass = -1;
  private pass = 0;
  private lastTime = 0;
  private readonly off: () => void;

  constructor(
    private readonly player: ClipPlayer,
    animations: AnimationClip[],
    private readonly audio: CueAudioSink | null,
  ) {
    this.clip = swallowSongClip(animations);
    this.off = player.on(this.onPlayer);
  }

  get available(): boolean {
    return this.clip !== null;
  }

  /** Engaged over the body clip (also while the player is paused). */
  get active(): boolean {
    return this.action !== null;
  }

  /** Time inside the song layer (s, Sing's timeline), or null when idle. */
  get time(): number | null {
    return this.action ? this.action.time : null;
  }

  /** Whether the song recording is sounding now. */
  get singing(): boolean {
    return this.voice !== null && this.voice.position() !== null;
  }

  /** Starts singing over the current body clip (Fly). False when it can't: no clip, Sing itself, CollectMud. */
  sing(opts: { loop?: boolean } = {}): boolean {
    const body = this.player.current;
    if (!this.clip || !body || !(SWALLOW_MODEL.singOver as readonly string[]).includes(body)) return false;
    this.stop();
    const a = this.player.mixer.clipAction(this.clip);
    a.reset();
    const loop = opts.loop ?? this.player.meta("Sing")?.loop ?? true;
    a.setLoop(loop ? LoopRepeat : LoopOnce, Infinity);
    a.clampWhenFinished = false;
    a.setEffectiveWeight(1);
    a.play();
    this.action = a;
    this.pass = 0;
    this.lastTime = 0;
    this.startedPass = -1;
    this.player.mixer.update(0);
    return true;
  }

  stop(): void {
    this.voice?.stop(VOICE_FADE);
    this.voice = null;
    this.action?.stop();
    this.action = null;
  }

  /** Call after player.update(): the mixer has already advanced the layer. */
  update(_delta: number): void {
    const a = this.action;
    if (!a) return;
    const body = this.player.current;
    // a finished one-pass song (loop: false) is disabled by three.js
    if (!body || !(SWALLOW_MODEL.singOver as readonly string[]).includes(body) || !a.enabled) {
      this.stop();
      return;
    }
    if (this.player.paused !== a.paused) {
      a.paused = this.player.paused;
      if (a.paused) {
        this.voice?.stop(VOICE_FADE);
        this.voice = null;
        this.startedPass = -1;
      }
    }
    if (a.paused) return;
    const t = a.time;
    if (t < this.lastTime) this.pass += 1;
    this.lastTime = t;
    this.syncVoice(t);
  }

  dispose(): void {
    this.stop();
    this.off();
  }

  private syncVoice(t: number): void {
    const cue = this.player.meta("Sing")?.cues[0];
    if (!cue || !this.audio) return;
    const end = cue.duration !== undefined ? cue.at + cue.duration : (this.clip?.duration ?? 0);
    if (t < cue.at || t >= end) {
      this.voice?.stop(VOICE_FADE);
      this.voice = null;
      return;
    }
    const offset = t - cue.at;
    if (this.voice) {
      const pos = this.voice.position();
      if (pos === null) {
        this.voice = null;
        return;
      }
      if (Math.abs(pos - offset) <= RESYNC) return;
      this.voice.stop(0.02);
      this.voice = null;
      this.startedPass = -1;
    }
    if (this.startedPass === this.pass) return;
    this.voice = this.audio.start(cue, offset, 1);
    if (this.voice) this.startedPass = this.pass;
  }

  private readonly onPlayer = (e: ClipPlayerEvent): void => {
    if (e.type === "stop") this.stop();
    else if (e.type === "play" && !(SWALLOW_MODEL.singOver as readonly string[]).includes(e.clip)) this.stop();
  };
}

/**
 * Sing's tracks for the song bones only, as an additive clip (same timeline as Sing): each frame is the
 * difference from Sing's first frame, where the bill is closed and the throat at rest.
 */
export function swallowSongClip(animations: AnimationClip[]): AnimationClip | null {
  const sing = animations.find((c) => c.name === "Sing");
  if (!sing) return null;
  const bones: readonly string[] = SWALLOW_MODEL.songBones;
  const tracks = sing.tracks.filter((t) => bones.includes(t.name.split(".")[0]!)).map((t) => t.clone());
  if (!tracks.length) return null;
  const clip = new AnimationClip("Sing:mouth", sing.duration, tracks);
  AnimationUtils.makeClipAdditive(clip, 0, sing, 30);
  clip.blendMode = AdditiveAnimationBlendMode;
  return clip;
}
