using System;
using System.Collections.Generic;
using System.Text;
using BepInEx;
using BepInEx.Configuration;
using BepInEx.Logging;
using BepInEx.Unity.IL2CPP;
using HarmonyLib;
using Il2CppInterop.Runtime.Injection;
using Il2CppInterop.Runtime.InteropTypes;
using Newtonsoft.Json.Linq;
using UnityEngine;
using Track = Nientum.Models.Track;
using TrackList = Il2CppSystem.Collections.Generic.List<Nientum.Models.Track>;
using TrackEnum = Il2CppSystem.Collections.Generic.IEnumerable<Nientum.Models.Track>;

namespace FreePlayProbe
{
    [BepInPlugin("com.songworkshop.freeplayprobe", "FreePlay Probe", "0.2.0")]
    public class Plugin : BasePlugin
    {
        internal static ManualLogSource L;
        internal static ConfigEntry<bool> CfgInject;
        internal static ConfigEntry<string> CfgTitle;
        internal static ConfigEntry<string> CfgKey;
        internal static GameBase.WebRequest TrackedReq;
        internal static Track CloneTrack;
        internal static bool FreePlayReady;
        internal static ConfigEntry<bool> CfgSkipBgm;
        internal static ConfigEntry<string> CfgAudio;
        internal static ConfigEntry<bool> CfgPatches;
        internal static ConfigEntry<bool> CfgMinPatches;
        internal static ConfigEntry<bool> CfgAutoStart;
        internal static ConfigEntry<string> CfgManifest;
        internal static ConfigEntry<string> CfgAutoStartKey;
        internal static ConfigEntry<bool> CfgAutoScroll;
        internal static ConfigEntry<int> CfgScrollToId;
        internal static ConfigEntry<bool> CfgNoDie;
        internal static ConfigEntry<int> CfgStartDifficulty;

        internal class SongDef
        {
            public int slot;
            public string key = "";
            public string orig = "";
            public string title = "";
            public string artist = "";
            public int diff0;
            public int diff1;
            public string audio = "";
            public string cover = "";
            public string coverRaw = "";
            public string coverThumbRaw = "";
            // 自制背景场景：部署脚本预处理好的 16:9 背景图 .rgba（int32 w + int32 h + 自底向上 RGBA32）；为空=用原版官方场景
            public string bgRaw = "";
            // 通用场景配置（scene.json，可为空=旧版海底默认特效）；duration=音频秒数（结束动画用）；endAnim=1 启用结束动画；endDir=结束动画 raw 帧目录
            public string scene = "";
            public float duration = 0f;
            public int endAnim = 0;
            public string endDir = "";
        }
        internal static readonly List<SongDef> Songs = new List<SongDef>();
        internal static readonly Dictionary<string, SongDef> SongByKey = new Dictionary<string, SongDef>();
        internal static readonly Dictionary<string, string> New2Orig = new Dictionary<string, string>();
        internal static readonly Dictionary<string, string> Orig2New = new Dictionary<string, string>();
        // 2026-12-26 新方案：只借用「不在官方 30 首列表里」的隐藏测试轨 theaterdoll / test 做槽位，
        // 官方曲目的 catalog 键、封面、谱面完全不改名 → 官方曲 100% 原样（Furfur 等不再被顶掉）。
        // 所以这里不再做任何 orig→new 的资源键映射（MapAssetKey 直接原样返回）。
        public static string MapAssetKey(string s)
        {
            return s;
        }
        internal static string CurrentStageKey = "";
        // 关卡加载时（StageMapLoader.LoadMap(freePlay)）就确定的当前曲目 key：早于 SetBGM/音频初始化，
        // 场景/地形/结束动画一律以它为准，避免切歌后沿用上一首的 Scene/背景（先打安岛再打死别串场景的根因）。
        internal static string PendingStageKey = "";
        // 舞台背景诊断：进入自制曲舞台后延迟 3 秒 dump 一次主题/背景层级，用于接入自定义背景场景
        internal static bool StageDiagPending = false;
        internal static int StageDiagAtFrame = -1;

        // ---- 步骤3：自定义封面（读取部署脚本预处理好的 .rgba：int32 w + int32 h + 自底向上 RGBA32 像素 → Texture2D.LoadRawTextureData → Sprite，按曲 key 缓存；coverRaw 为空则完全不参与）----
        internal static readonly Dictionary<string, Sprite> CustomCoverCache = new Dictionary<string, Sprite>();
        internal static string CoverKeyOf(string arg)
        {
            if (string.IsNullOrEmpty(arg)) return null;
            try
            {
                foreach (var s in Songs)
                {
                    if (!string.IsNullOrEmpty(s.coverRaw) && !string.IsNullOrEmpty(s.key) && arg.Contains(s.key)) return s.key;
                }
            }
            catch { }
            return null;
        }
        internal static Sprite GetCustomCoverSprite(string songKey, bool thumb)
        {
            try
            {
                string ck = songKey + (thumb ? "#t" : "#c");
                Sprite sp;
                // 注意：Sprite/Texture2D 是非场景对象，切场景（进舞台再返回选曲）后会被 Unity 销毁；
                // 缓存里留下的旧对象 Unity 判空为 true（C# 引用非 null），必须用 Unity 的 != null 判断并重建，
                // 否则回选曲界面时会回落成 TEST 占位封面。
                if (CustomCoverCache.TryGetValue(ck, out sp))
                {
                    if (sp != null) return sp;
                    CustomCoverCache.Remove(ck);
                }
                SongDef sd = null;
                foreach (var s in Songs) { if (s.key == songKey) { sd = s; break; } }
                if (sd == null) return null;
                string path = thumb && !string.IsNullOrEmpty(sd.coverThumbRaw) ? sd.coverThumbRaw : sd.coverRaw;
                if (string.IsNullOrEmpty(path) || !System.IO.File.Exists(path)) return null;
                byte[] raw = System.IO.File.ReadAllBytes(path);
                if (raw.Length < 8) { L.LogWarning("[Cover] raw too small: " + path); return null; }
                int w = BitConverter.ToInt32(raw, 0);
                int h = BitConverter.ToInt32(raw, 4);
                int need = w * h * 4;
                if (w <= 0 || h <= 0 || w > 4096 || h > 4096 || raw.Length - 8 < need) { L.LogWarning("[Cover] raw header bad: " + w + "x" + h + " len=" + raw.Length); return null; }
                var tex = new Texture2D(w, h, TextureFormat.RGBA32, false);
                var handle = System.Runtime.InteropServices.GCHandle.Alloc(raw, System.Runtime.InteropServices.GCHandleType.Pinned);
                try
                {
                    System.IntPtr p = new System.IntPtr(handle.AddrOfPinnedObject().ToInt64() + 8);
                    tex.LoadRawTextureData(p, need);
                    tex.Apply(false, false);
                }
                finally { handle.Free(); }
                sp = Sprite.Create(tex, new Rect(0f, 0f, (float)w, (float)h), new Vector2(0.5f, 0.5f), 100f);
                CustomCoverCache[ck] = sp;
                L.LogInfo("[Cover] custom " + (thumb ? "thumb" : "cover") + " sprite loaded for " + songKey + " " + w + "x" + h + " <- " + path);
                return sp;
            }
            catch (Exception e)
            {
                try { L.LogWarning("[Cover] load fail: " + e.GetType().Name + " " + e.Message); } catch { }
                return null;
            }
        }

        // ---- 迷你 JSON 解析（不依赖 Newtonsoft，规避 IL2CPP 互操作坑）----
        static string JsonStr(string s, int[] pos)
        {
            // s[pos] == '"'
            var sb = new System.Text.StringBuilder();
            int i = pos[0] + 1;
            while (i < s.Length)
            {
                char c = s[i];
                if (c == '"') { i++; break; }
                if (c == '\\' && i + 1 < s.Length)
                {
                    char n = s[i + 1];
                    if (n == 'n') sb.Append('\n');
                    else if (n == 't') sb.Append('\t');
                    else if (n == 'r') sb.Append('\r');
                    else if (n == 'u' && i + 5 < s.Length)
                    {
                        sb.Append((char)Convert.ToInt32(s.Substring(i + 2, 4), 16));
                        i += 4;
                    }
                    else sb.Append(n);
                    i += 2;
                    continue;
                }
                sb.Append(c); i++;
            }
            pos[0] = i;
            return sb.ToString();
        }
        static void JsonWs(string s, int[] pos) { while (pos[0] < s.Length && char.IsWhiteSpace(s[pos[0]])) pos[0]++; }
        internal static object JsonVal(string s, int[] pos)
        {
            JsonWs(s, pos);
            if (pos[0] >= s.Length) return null;
            char c = s[pos[0]];
            if (c == '"') return JsonStr(s, pos);
            if (c == '{')
            {
                var d = new Dictionary<string, object>();
                pos[0]++; JsonWs(s, pos);
                if (pos[0] < s.Length && s[pos[0]] == '}') { pos[0]++; return d; }
                while (pos[0] < s.Length)
                {
                    JsonWs(s, pos);
                    string k = JsonStr(s, pos);
                    JsonWs(s, pos);
                    if (pos[0] < s.Length && s[pos[0]] == ':') pos[0]++;
                    d[k] = JsonVal(s, pos);
                    JsonWs(s, pos);
                    if (pos[0] < s.Length && s[pos[0]] == ',') { pos[0]++; continue; }
                    if (pos[0] < s.Length && s[pos[0]] == '}') { pos[0]++; break; }
                    break;
                }
                return d;
            }
            if (c == '[')
            {
                var a = new List<object>();
                pos[0]++; JsonWs(s, pos);
                if (pos[0] < s.Length && s[pos[0]] == ']') { pos[0]++; return a; }
                while (pos[0] < s.Length)
                {
                    a.Add(JsonVal(s, pos));
                    JsonWs(s, pos);
                    if (pos[0] < s.Length && s[pos[0]] == ',') { pos[0]++; continue; }
                    if (pos[0] < s.Length && s[pos[0]] == ']') { pos[0]++; break; }
                    break;
                }
                return a;
            }
            int st = pos[0];
            while (pos[0] < s.Length && ",}] \t\r\n".IndexOf(s[pos[0]]) < 0) pos[0]++;
            return s.Substring(st, pos[0] - st);
        }
        internal static object ParseJsonText(string txt) { int[] pos = new int[] { 0 }; return JsonVal(txt.TrimStart('\uFEFF'), pos); }
        internal static object ParseJsonFile(string path)
        {
            try { if (string.IsNullOrEmpty(path) || !System.IO.File.Exists(path)) return null; return ParseJsonText(System.IO.File.ReadAllText(path)); } catch { return null; }
        }
        internal static string DictStr(Dictionary<string, object> d, string k, string def)
        {
            object v;
            if (d != null && d.TryGetValue(k, out v) && v != null) return Convert.ToString(v);
            return def;
        }
        internal static int DictInt(Dictionary<string, object> d, string k, int def)
        {
            object v;
            if (d != null && d.TryGetValue(k, out v) && v != null) { try { return (int)Math.Round(double.Parse(Convert.ToString(v), System.Globalization.CultureInfo.InvariantCulture)); } catch { } }
            return def;
        }
        internal static float DictFloat(Dictionary<string, object> d, string k, float def)
        {
            object v;
            if (d != null && d.TryGetValue(k, out v) && v != null) { try { return float.Parse(Convert.ToString(v), System.Globalization.CultureInfo.InvariantCulture); } catch { } }
            return def;
        }
        internal static bool DictBool(Dictionary<string, object> d, string k, bool def)
        {
            object v;
            if (d != null && d.TryGetValue(k, out v) && v != null) { try { string t = Convert.ToString(v).ToLowerInvariant(); if (t == "true" || t == "1") return true; if (t == "false" || t == "0") return false; } catch { } }
            return def;
        }

        // 新槽位表（必须与 build_slots.SLOTS 一致）：只把两个隐藏测试轨改名成 track.sw*，官方 30 首一律不动。
        // 这两个 orig key 不会被任何官方曲/UI 用到，所以不做 orig→new 反向映射（官方曲用原 key 就能查到自己）。
        static readonly string[][] SlotTable = new string[][]
        {
            new[] { "track.theaterdoll", "track.sw000000001" },
            new[] { "track.test", "track.sw02" },
        };
        internal static void RegisterSlotTable()
        {
            // 只登记「新 key → 原 key」用于日志/调试（SetBGM 的 FMOD 代理另走 luckycoaster）；不做 orig→new 资源重定向
            foreach (var pr in SlotTable)
            {
                New2Orig[pr[1]] = pr[0];
            }
        }

        static void LoadManifest()
        {
            try
            {
                RegisterSlotTable();
                string mp = CfgManifest.Value;
                if (string.IsNullOrEmpty(mp) || !System.IO.File.Exists(mp)) { L.LogWarning("[Probe] manifest not found: " + mp); return; }
                string txt = System.IO.File.ReadAllText(mp).TrimStart('\uFEFF');
                int[] pos = new int[] { 0 };
                var root = JsonVal(txt, pos) as Dictionary<string, object>;
                object sv;
                var arr = (root != null && root.TryGetValue("songs", out sv)) ? sv as List<object> : null;
                if (arr == null) { L.LogWarning("[Probe] manifest has no songs[]"); return; }
                for (int ii = 0; ii < arr.Count; ii++)
                {
                    var d = arr[ii] as Dictionary<string, object>;
                    if (d == null) continue;
                    var s = new SongDef();
                    s.slot = DictInt(d, "slot", 0);
                    s.key = DictStr(d, "key", "");
                    s.orig = DictStr(d, "orig", "");
                    s.title = DictStr(d, "title", "Song " + s.slot);
                    s.artist = DictStr(d, "artist", "SongWorkshop");
                    s.diff0 = DictInt(d, "diff0", 0);
                    s.diff1 = DictInt(d, "diff1", 0);
                    s.audio = DictStr(d, "audio", "");
                    s.cover = DictStr(d, "cover", "");
                    s.coverRaw = DictStr(d, "coverRaw", "");
                    s.coverThumbRaw = DictStr(d, "coverThumbRaw", "");
                    s.bgRaw = DictStr(d, "bgRaw", "");
                    s.scene = DictStr(d, "scene", "");
                    s.duration = DictFloat(d, "duration", 0f);
                    s.endAnim = DictInt(d, "endAnim", 0);
                    s.endDir = DictStr(d, "endDir", "");
                    if (string.IsNullOrEmpty(s.key)) continue;
                    Songs.Add(s);
                    SongByKey[s.key] = s;
                    // 注意：不再把 orig↔key 写进 Orig2New/New2Orig —— 官方曲没有任何改名，不能重定向
                    L.LogInfo("[Probe] manifest song: slot=" + s.slot + " key=" + s.key + " title=" + s.title + " artist=" + s.artist + " diff=" + s.diff0 + "/" + s.diff1 + " audio=" + s.audio + " coverRaw=" + s.coverRaw + " bgRaw=" + s.bgRaw + " scene=" + s.scene + " dur=" + s.duration + " endAnim=" + s.endAnim + " endDir=" + s.endDir);
                }
                L.LogInfo("[Probe] manifest loaded: " + Songs.Count + " songs");
            }
            catch (Exception e) { L.LogError("[Probe] LoadManifest err: " + e); }
        }
        public override void Load()
        {
            L = Log;
            CfgInject = Config.Bind("Probe", "InjectClone", true, "向曲库追加一首克隆曲");
            CfgTitle = Config.Bind("Probe", "CloneTitle", "SongWorkshop Test", "克隆曲标题");
            CfgKey = Config.Bind("Probe", "CloneKey", "songworkshop_test", "克隆曲 TrackItemKey");
            CfgSkipBgm = Config.Bind("Probe", "SkipOfficialBGM", false, "true=不触发官方 PlayBGM（实验：检测舞台时钟是否依赖 FMOD）");
            CfgAudio = Config.Bind("Probe", "CustomAudio", "", "自定义歌曲音频文件路径（mp3/wav）；非空则静音官方 BGM 并播放该文件，跟随舞台时钟同步");
            CfgPatches = Config.Bind("Probe", "EnablePatches", true, "调试用：false=不挂 Harmony 补丁");
            CfgMinPatches = Config.Bind("Probe", "MinimalPatches", true, "true=只挂演示必需补丁（LoadFreePlay/SetFilterAndSort/InitUI/SetBGM），排查崩溃用");
            CfgAutoStart = Config.Bind("Probe", "AutoStart", true, "false=滚到克隆曲后停在选曲界面（便于截封面图）");
            CfgManifest = Config.Bind("Probe", "ManifestPath", "", "多曲清单 JSON（由曲工坊部署脚本写入）");
            CfgAutoStartKey = Config.Bind("Probe", "AutoStartKey", "", "AutoStart 时要开演的曲目 key；空=清单第一首");
            CfgAutoScroll = Config.Bind("Probe", "AutoScroll", true, "true=自动滚到第1首自制曲（SetScrollToList）；false=不滚动，保留原生首项选中");
            CfgScrollToId = Config.Bind("Probe", "ScrollToId", 990001, "AutoScroll 时滚到的 Track ID（默认 990001=自制曲；测试官方槽位用）");
            CfgNoDie = Config.Bind("Probe", "NoDie", false, "调试/自动测试用：true=舞台里把 IngameScene.NotDie 置 true，不因 miss 掉血死亡重开");
            CfgStartDifficulty = Config.Bind("Probe", "StartDifficulty", -1, "调试/自动测试用：>=0 时自动开演前切换难度 0=Normal 1=Hard；-1=不切换");
                        LoadManifest();
            L.LogInfo("[Probe] Load start");
            try
            {
                ClassInjector.RegisterTypeInIl2Cpp<ProbeBehaviour>();
                AddComponent<ProbeBehaviour>();
                L.LogInfo("[Probe] behaviour added");
            }
            catch (Exception e) { L.LogError("[Probe] add behaviour failed: " + e); }
            try
            {
                var h = new Harmony("com.songworkshop.freeplayprobe");
                if (CfgPatches.Value)
                {
                if (CfgMinPatches.Value)
                {
                L.LogInfo("[Probe] applying MINIMAL patch set");
                h.PatchAll(typeof(PatchLoadFreePlay));
                h.PatchAll(typeof(PatchLoadMapFree));
                h.PatchAll(typeof(PatchCreateThemeSegments));
                h.PatchAll(typeof(PatchGetEndOfTrack));
                h.PatchAll(typeof(PatchGetLastEventTime));
                h.PatchAll(typeof(PatchSetFilterAndSort));
                h.PatchAll(typeof(PatchFreePlayUIInitUI));
                h.PatchAll(typeof(PatchSetBGM));
                h.PatchAll(typeof(PatchStopCurrentBGM));
                h.PatchAll(typeof(PatchIngameLoadFreePlay));
                h.PatchAll(typeof(PatchPlayTrackSound));
                h.PatchAll(typeof(PatchIngameGetCurrentTime));
                h.PatchAll(typeof(PatchIngameAdjustTime));
                h.PatchAll(typeof(PatchIngameLateUpdate));
                h.PatchAll(typeof(PatchIngamePause));
                h.PatchAll(typeof(PatchIngameResume));
                h.PatchAll(typeof(PatchPreviewSound));
                h.PatchAll(typeof(PatchGetTrackThumbnail));
                h.PatchAll(typeof(PatchGetTrackCoverLog));
                h.PatchAll(typeof(PatchLoadTrackCover));
                h.PatchAll(typeof(PatchGetLockType));
                h.PatchAll(typeof(PatchActionScrollEnd));
                h.PatchAll(typeof(PatchActionScrollTic));
                h.PatchAll(typeof(PatchGetUnlockDescription));
                }
                else
                {
                L.LogInfo("[Probe] applying FULL patch set");
                h.PatchAll(typeof(PatchRefreshTrackUI));
                h.PatchAll(typeof(PatchInitFreePlayAsync));
                h.PatchAll(typeof(PatchGoFreePlay));
                h.PatchAll(typeof(PatchLoadFreePlay));
                h.PatchAll(typeof(PatchLoadMapFree));
                h.PatchAll(typeof(PatchCreateThemeSegments));
                h.PatchAll(typeof(PatchGetEndOfTrack));
                h.PatchAll(typeof(PatchGetLastEventTime));
                h.PatchAll(typeof(PatchLoadTrackCover));
                h.PatchAll(typeof(PatchWebJson));
                h.PatchAll(typeof(PatchWebData));
                h.PatchAll(typeof(PatchWebItem));
                h.PatchAll(typeof(PatchWebJsonLower));
                h.PatchAll(typeof(PatchGetTrackAsync));
                h.PatchAll(typeof(PatchApiGetTracksFinished));
                h.PatchAll(typeof(PatchApiGetTracksSet));
                h.PatchAll(typeof(PatchUpdateInitialInfo));
                h.PatchAll(typeof(PatchRefreshInitialInfoQuietly));
                h.PatchAll(typeof(PatchApiInitialSetTracks));
                h.PatchAll(typeof(PatchWebDataSet));
                h.PatchAll(typeof(PatchWebJsonSet));
                h.PatchAll(typeof(PatchWebSend));
                h.PatchAll(typeof(PatchUpdateDefaultResponse));
                h.PatchAll(typeof(PatchUserSetTracks));
                h.PatchAll(typeof(PatchPushScene));
                h.PatchAll(typeof(PatchInitFreePlayTrack));
                h.PatchAll(typeof(PatchSetFilterAndSort));
                h.PatchAll(typeof(PatchFreePlayUIOnInitialize));
                h.PatchAll(typeof(PatchFreePlayUIInitUI));
                h.PatchAll(typeof(PatchFPSceneInit));
                h.PatchAll(typeof(PatchFPSceneBeforeUI));
                h.PatchAll(typeof(PatchIngameLoadFreePlay));
                h.PatchAll(typeof(PatchGameStartProcess));
                h.PatchAll(typeof(PatchGameStart));
                h.PatchAll(typeof(PatchSetBGM));
                h.PatchAll(typeof(PatchLoadBGM));
                h.PatchAll(typeof(PatchPlayBGM));
                h.PatchAll(typeof(PatchPlayTrackSound));
                h.PatchAll(typeof(PatchStopCurrentBGM));
                }
                }
                L.LogInfo("[Probe] harmony patches applied");
            }
            catch (Exception e) { L.LogError("[Probe] harmony failed: " + e); }
        }
    }

    public class ProbeBehaviour : MonoBehaviour
    {
        public ProbeBehaviour(IntPtr ptr) : base(ptr) { }
        private bool dumped;
        private bool injected;
        private bool sceneTried;
        private int titleStep;
        private bool listLogged;
        private int listLoggedAt;
        private bool startTried;
        private bool scrollTried;
        private int scrollAt;
        private int injectedAtTick;
        private int tick;
        private int lastCount = -2;
        private string lastRuntime = "";

        private void LateUpdate()
        {
            try { StageFx.ApplyCameraZoom(); } catch { }
            try { if (Plugin.FreePlayReady) ProbeUtil.EnforceCustomRowStyle(tick); } catch { }
        }

        private void Update()
        {
            tick++;
            if (tick % 300 == 0) Plugin.L.LogInfo("[Probe] hb tick=" + tick + " t=" + UnityEngine.Time.realtimeSinceStartup.ToString("0.0") + " paused=" + UnityEngine.Time.timeScale);
            if (tick % 60 == 0)
            {
                try
                {
                    var so = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<StageSoundController>());
                    if (so != null && so.Pointer != IntPtr.Zero)
                    {
                        var ssc = so.TryCast<StageSoundController>();
                        string info = "bgm=" + ssc.bgmName + " started=" + ssc.isBGMStarted + " load=" + ssc.IsBgmLoad;
                        try
                        {
                            int pos = -1;
                            var r = ssc.currentBgm.getTimelinePosition(out pos);
                            info += " tl=" + pos + " r=" + r;
                        }
                        catch (Exception pe) { info += " tlErr=" + pe.GetType().Name; }
                        Plugin.L.LogInfo("[Probe] SSC " + info);
                    }
                }
                catch (Exception se) { }
            }
            try { if (Plugin.CfgNoDie.Value) { var igg0 = AudioOverride.FindIngame(); if (igg0 != null) igg0.NotDie = true; } } catch { }
            try { AudioOverride.Tick(); } catch (Exception ae) { if (tick % 600 == 0) Plugin.L.LogError("[Audio] " + ae); }
            try { StageBg.TickCustom(); } catch (Exception cbe) { if (tick % 300 == 0) Plugin.L.LogError("[StageBg] tick exc: " + cbe); }
            try { StageNoteClean.Tick(); } catch { }
            try { StageEndAnim.Tick(); } catch { }
            try { if (Plugin.StageDiagAtFrame > 0 && UnityEngine.Time.frameCount >= Plugin.StageDiagAtFrame && tick % 30 == 0) { Plugin.StageDiagAtFrame = -1; StageBg.Dump(); } } catch (Exception bge) { Plugin.StageDiagAtFrame = -1; Plugin.L.LogWarning("[StageBg] diag exc: " + bge); }
            if (Plugin.CfgAutoStart.Value && injected && titleStep == 0 && tick % 120 == 0 && tick - injectedAtTick > 400)
            {
                try
                {
                    var gm = GameMaster.Instance;
                    if (gm != null && gm.Pointer != IntPtr.Zero && gm.eSceneType == ESceneType.Title)
                    {
                        var o = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<Nientum.TitleUIScene>());
                        bool found = o != null && o.Pointer != IntPtr.Zero;
                        Plugin.L.LogInfo("[Probe] TitleUIScene found=" + found);
                        if (found)
                        {
                            var tus = o.TryCast<Nientum.TitleUIScene>();
                            if (tus != null)
                            {
                                titleStep = 1;
                                Plugin.L.LogInfo("[Probe] calling TitleUIScene.ActionPressToStart()");
                                tus.ActionPressToStart();
                                Plugin.L.LogInfo("[Probe] ActionPressToStart returned");
                            }
                        }
                    }
                }
                catch (Exception ex) { Plugin.L.LogError("[Probe] title step1 exc: " + ex); titleStep = -1; }
            }
            if (titleStep >= 1 && titleStep <= 8 && tick % 120 == 0)
            {
                titleStep++;
                try
                {
                    var arr = UnityEngine.Object.FindObjectsOfType(Il2CppInterop.Runtime.Il2CppType.Of<UISelectableButtonGoToFreePlay>(), true);
                    int n = arr == null ? -1 : arr.Length;
                    Plugin.L.LogInfo("[Probe] UISelectableButtonGoToFreePlay count=" + n);
                    if (n > 0)
                    {
                        for (int i = 0; i < n; i++)
                        {
                            try { Plugin.L.LogInfo("[Probe]  btn " + i + ": " + arr[i].name); } catch { }
                        }
                        var btn = arr[0].TryCast<UISelectableButtonGoToFreePlay>();
                        if (btn != null)
                        {
                            Plugin.L.LogInfo("[Probe] invoking InvokeAction on " + btn.name);
                            btn.InvokeAction();
                            titleStep = 99;
                        }
                    }
                }
                catch (Exception ex) { Plugin.L.LogError("[Probe] title step2 exc: " + ex); }
            }
            try { if (Plugin.FreePlayReady) ProbeUtil.TickCustomRowRefresh(tick); } catch { }
            if (Plugin.FreePlayReady && !listLogged && tick % 180 == 0)
            {
                try
                {
                    var fsObj = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<FreePlayUIScene>());
                    Plugin.L.LogInfo("[Probe] FreePlayUIScene found=" + (fsObj != null && fsObj.Pointer != IntPtr.Zero));
                    if (fsObj != null && fsObj.Pointer != IntPtr.Zero)
                    {
                        var fs = fsObj.TryCast<FreePlayUIScene>();
                        var sv = fs.ControlFreePlayScrollView;
                        if (sv != null && sv.Pointer != IntPtr.Zero)
                        {
                            var all = sv.freePlayTrackAllList;
                            if (all != null && all.Pointer != IntPtr.Zero)
                            {
                                int n = all.Count;
                                Plugin.L.LogInfo("[Probe] freePlayTrackAllList count=" + n);
                                if (n > 0) { listLogged = true; listLoggedAt = tick; }
                                for (int i = 0; i < n; i++)
                                {
                                    var ft = all[i];
                                    if (ft == null || ft.Pointer == IntPtr.Zero) { Plugin.L.LogInfo("[Probe]  #" + i + " <null>"); continue; }
                                    var tr = ft.Track;
                                    string key = (tr != null && tr.Pointer != IntPtr.Zero) ? tr.TrackItemKey : "?";
                                    Plugin.L.LogInfo("[Probe]  #" + i + " title='" + ft.Title + "' key=" + key + " canPlay=" + ft.IsCanPlay);
                                }
                                try
                                {
                                    int unlocked = 0;
                                    for (int i = 0; i < n; i++)
                                    {
                                        var ft2 = all[i];
                                        if (ft2 == null || ft2.Pointer == IntPtr.Zero) continue;
                                        var tr2 = ft2.Track;
                                        if (tr2 != null && tr2.Pointer != IntPtr.Zero && (Plugin.SongByKey.ContainsKey(tr2.TrackItemKey) || tr2.TrackItemKey == Plugin.CfgKey.Value))
                                        {
                                            ft2.IsCanPlay = true;
                                            unlocked++;
                                            Plugin.L.LogInfo("[Probe] set IsCanPlay=true on clone #" + i + " -> now " + ft2.IsCanPlay);
                                        }
                                    }
                                    if (unlocked == 0) Plugin.L.LogWarning("[Probe] clone not found in list for unlock");
                                }
                                catch (Exception ex2) { Plugin.L.LogWarning("[Probe] canPlay unlock fail: " + ex2.Message); }
                                try
                                {
                                    var curItem = sv.currentFreePlayListItem;
                                    if (curItem != null && curItem.Pointer != IntPtr.Zero)
                                    {
                                        var curFt = curItem.currentFreePlayTrack;
                                        var curTr = (curFt != null && curFt.Pointer != IntPtr.Zero) ? curFt.Track : null;
                                        string ck = (curTr != null && curTr.Pointer != IntPtr.Zero) ? curTr.TrackItemKey : "?";
                                        Plugin.L.LogInfo("[Probe] selected item key=" + ck + " index=" + curItem.index + " canPlay=" + (curFt != null ? curFt.IsCanPlay.ToString() : "?"));
                                    }
                                    else Plugin.L.LogInfo("[Probe] selected item = null");
                                }
                                catch (Exception ex2) { Plugin.L.LogWarning("[Probe] selected read fail: " + ex2.Message); }
                                try
                                {
                                    var ti = fs.ControlFreePlayTrackInfo;
                                    if (ti != null && ti.Pointer != IntPtr.Zero)
                                        Plugin.L.LogInfo("[Probe] trackInfo lockType=" + ti.GetLockType() + " curDiff=" + fs.currentDifficulty);
                                }
                                catch (Exception ex2) { Plugin.L.LogWarning("[Probe] lockType read fail: " + ex2.Message); }
                            }
                            else Plugin.L.LogWarning("[Probe] freePlayTrackAllList is null");
                        }
                        else Plugin.L.LogWarning("[Probe] ControlFreePlayScrollView null");
                    }
                }
                catch (Exception ex) { Plugin.L.LogError("[Probe] list dump exc: " + ex); }
            }
            if (Plugin.CfgAutoScroll.Value && listLogged && !scrollTried && tick - listLoggedAt > 180 && tick % 60 == 0)
            {
                scrollTried = true;
                scrollAt = tick;
                try
                {
                    var fsObj3 = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<FreePlayUIScene>());
                    if (fsObj3 != null && fsObj3.Pointer != IntPtr.Zero)
                    {
                        var fs3 = fsObj3.TryCast<FreePlayUIScene>();
                        var sv3 = fs3.ControlFreePlayScrollView;
                        if (sv3 != null && sv3.Pointer != IntPtr.Zero)
                        {
                            Plugin.L.LogInfo("[Probe] calling SetScrollToList(" + Plugin.CfgScrollToId.Value + ") ...");
                            sv3.SetScrollToList(Plugin.CfgScrollToId.Value);
                            Plugin.L.LogInfo("[Probe] SetScrollToList returned");
                        }
                        else Plugin.L.LogWarning("[Probe] scrollView null before SetScrollToList");
                    }
                    else Plugin.L.LogWarning("[Probe] FreePlayUIScene gone before scroll");
                }
                catch (Exception ex) { Plugin.L.LogError("[Probe] SetScrollToList exc: " + ex); }
            }
            if (scrollTried && !startTried && tick - scrollAt > 60 && tick % 120 == 0)
            {
                try
                {
                    var fsObjD = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<FreePlayUIScene>());
                    if (fsObjD != null && fsObjD.Pointer != IntPtr.Zero)
                    {
                        var fsD = fsObjD.TryCast<FreePlayUIScene>();
                        var svD = fsD.ControlFreePlayScrollView;
                        string k = "?"; int idx = -1;
                        if (svD != null && svD.Pointer != IntPtr.Zero)
                        {
                            var ci = svD.currentFreePlayListItem;
                            if (ci != null && ci.Pointer != IntPtr.Zero)
                            {
                                idx = ci.index;
                                var ft = ci.currentFreePlayTrack;
                                var tr = (ft != null && ft.Pointer != IntPtr.Zero) ? ft.Track : null;
                                if (tr != null && tr.Pointer != IntPtr.Zero) k = tr.TrackItemKey;
                            }
                        }
                        var tiD = fsD.ControlFreePlayTrackInfo;
                        string lk = "?";
                        try { if (tiD != null && tiD.Pointer != IntPtr.Zero) lk = tiD.GetLockType().ToString(); } catch { }
                        Plugin.L.LogInfo("[Probe] state sel=" + k + " idx=" + idx + " diff=" + fsD.currentDifficulty + " lock=" + lk + " tick=" + tick);
                    }
                }
                catch (Exception exD) { Plugin.L.LogWarning("[Probe] state dump exc: " + exD.Message); }
            }
            int anchorAt = scrollTried ? scrollAt : listLoggedAt;
            if (Plugin.CfgAutoStart.Value && (scrollTried || (!Plugin.CfgAutoScroll.Value && listLogged)) && !startTried && tick - anchorAt > 180 && tick % 60 == 0)
            {
                try
                {
                    var fsObj2 = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<FreePlayUIScene>());
                    if (fsObj2 == null || fsObj2.Pointer == IntPtr.Zero) return;
                    var fs2 = fsObj2.TryCast<FreePlayUIScene>();
                    var sv2 = fs2.ControlFreePlayScrollView;
                    var cur = (sv2 != null && sv2.Pointer != IntPtr.Zero) ? sv2.currentFreePlayListItem : null;
                    string ck = "?";
                    if (cur != null && cur.Pointer != IntPtr.Zero)
                    {
                        var curFt = cur.currentFreePlayTrack;
                        var curTr = (curFt != null && curFt.Pointer != IntPtr.Zero) ? curFt.Track : null;
                        if (curTr != null && curTr.Pointer != IntPtr.Zero) ck = curTr.TrackItemKey;
                    }
                    Plugin.L.LogInfo("[Probe] after scroll selected key=" + ck + " diff=" + fs2.currentDifficulty + " (target " + Plugin.CfgKey.Value + ")");
                    bool isOurs = Plugin.SongByKey.ContainsKey(ck) || ck == Plugin.CfgKey.Value;
                    string wantKey = Plugin.CfgAutoStartKey.Value;
                    if (!string.IsNullOrEmpty(wantKey)) isOurs = (ck == wantKey);
                    if (isOurs && tick - anchorAt > 240)
                    {
                        startTried = true;
                        int wantDiff = Plugin.CfgStartDifficulty.Value;
                        if (wantDiff >= 0)
                        {
                            try
                            {
                                int curDiff = 0; try { curDiff = fs2.currentDifficulty; } catch { }
                                if (curDiff != wantDiff)
                                {
                                    Plugin.L.LogInfo("[Probe] switching difficulty " + curDiff + " -> " + wantDiff);
                                    fs2.ActionChangeDifficultyMode(wantDiff);
                                    try { Plugin.L.LogInfo("[Probe] difficulty now=" + fs2.currentDifficulty); } catch { }
                                }
                            }
                            catch (Exception dwe) { Plugin.L.LogWarning("[Probe] switch difficulty fail: " + dwe.Message); }
                        }
                        Plugin.L.LogInfo("[Probe] calling FreePlayUIScene.GameStartProcess() ...");
                        fs2.GameStartProcess();
                        Plugin.L.LogInfo("[Probe] GameStartProcess returned");
                    }
                }
                catch (Exception ex) { Plugin.L.LogError("[Probe] start flow exc: " + ex); }
            }
            if (false && injected && !sceneTried && tick - injectedAtTick > 300 && tick % 60 == 0)
            {
                try
                {
                    var gm = GameMaster.Instance;
                    if (gm == null || gm.Pointer == IntPtr.Zero) return;
                    if (gm.eSceneType != ESceneType.Title) return; // 等游戏启动流程走到标题后再切换
                    sceneTried = true;
                    Plugin.L.LogInfo("[Probe] eSceneType=" + gm.eSceneType + ", calling GoFreePlay(clone, 0) ...");
                    gm.GoFreePlay(Plugin.CloneTrack, 0);
                    Plugin.L.LogInfo("[Probe] GoFreePlay returned");
                }
                catch (Exception ex) { Plugin.L.LogError("[Probe] PushScene exc: " + ex); }
            }
            if (tick % 60 == 0)
            {
                try
                {
                    var popObj = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<MobileDLCPurchaseUIPopup>());
                    if (popObj != null && popObj.Pointer != IntPtr.Zero)
                    {
                        var pop = popObj.TryCast<MobileDLCPurchaseUIPopup>();
                        Plugin.L.LogInfo("[Probe] MobileDLCPurchaseUIPopup found -> ClosePopup(false)");
                        pop.ClosePopup(false);
                    }
                }
                catch (Exception ex) { Plugin.L.LogWarning("[Probe] popup check: " + ex.Message); }
            }
            if (tick % 60 == 0)
            {
                try
                {
                    var req = Plugin.TrackedReq;
                    if (req != null && req.Pointer != IntPtr.Zero)
                    {
                        var resp = req.Response;
                        if (resp != null && resp.Pointer != IntPtr.Zero)
                        {
                            string body = null;
                            try { body = resp.BodyText; } catch { }
                            string dumpPath = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "nientum_probe_initialinfo.json");
                            if (!string.IsNullOrEmpty(body) && body.Length > 1000 && !System.IO.File.Exists(dumpPath))
                            {
                                System.IO.File.WriteAllText(dumpPath, body);
                                Plugin.L.LogInfo("[Probe] saved initialinfo response, len=" + body.Length);
                            }
                        }
                    }
                }
                catch (Exception ex) { Plugin.L.LogWarning("[Probe] resp poll: " + ex.Message); }
            }
            // 诊断：FreePlay 场景 UI 状态快照（每 5 秒）
            if (Plugin.FreePlayReady && tick % 300 == 0)
            {
                try
                {
                    var fo = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<FreePlayUIScene>());
                    if (fo != null && fo.Pointer != IntPtr.Zero)
                    {
                        var f = fo.TryCast<FreePlayUIScene>();
                        string s = "[Diag] sceneAct=" + f.gameObject.activeInHierarchy;
                        try { s += " sceneScale=" + f.transform.localScale.x.ToString("0.00"); } catch { }
                        var sv = f.ControlFreePlayScrollView;
                        if (sv != null && sv.Pointer != IntPtr.Zero)
                        {
                            try { s += " svScale=" + sv.transform.localScale.x.ToString("0.00") + " svAct=" + sv.gameObject.activeInHierarchy; } catch { }
                            try { s += " svChild=" + sv.transform.childCount; } catch { }
                            try { s += " svPos=" + sv.transform.position.x.ToString("0") + "," + sv.transform.position.y.ToString("0"); } catch { }
                            var ci = sv.currentFreePlayListItem;
                            if (ci != null && ci.Pointer != IntPtr.Zero)
                            {
                                try { s += " curIdx=" + ci.index + " curScale=" + ci.transform.localScale.x.ToString("0.00"); } catch { }
                            }
                            else s += " cur=null";
                        }
                        var ti = f.ControlFreePlayTrackInfo;
                        if (ti != null && ti.Pointer != IntPtr.Zero)
                        {
                            try { s += " tiAct=" + ti.gameObject.activeInHierarchy + " tiScale=" + ti.transform.localScale.x.ToString("0.00") + " tiPos=" + ti.transform.position.x.ToString("0") + "," + ti.transform.position.y.ToString("0"); } catch { }
                            var tft = ti.currentFreePlayTrack;
                            s += " tiTrack=" + ((tft != null && tft.Pointer != IntPtr.Zero) ? tft.Title : "null");
                        }
                        else s += " ti=null";
                        Plugin.L.LogInfo(s);
                    }
                }
                catch (Exception dg) { Plugin.L.LogWarning("[Diag] exc: " + dg.Message); }
            }
            if (tick % 120 != 0) return; // 每 ~2 秒
            try
            {
                var user = GameBase.Global.User;
                if (user == null || user.Pointer == IntPtr.Zero)
                {
                    if (lastRuntime != "user-null") { lastRuntime = "user-null"; Plugin.L.LogInfo("[Probe] waiting for Global.User ..."); }
                    return;
                }
                var tracks = user.Tracks;
                if (tracks == null || tracks.Pointer == IntPtr.Zero)
                {
                    if (lastRuntime != "tracks-null") { lastRuntime = "tracks-null"; Plugin.L.LogInfo("[Probe] User exists, but User.Tracks is null. userClass=" + ProbeUtil.NativeClassName(user)); }
                    return;
                }

                int count = -1;
                var asList = tracks.TryCast<TrackList>();
                string rt = asList != null ? "List<Track>" : "other:" + ProbeUtil.NativeClassName(tracks);
                if (asList != null)
                {
                    count = asList.Count;
                }
                else
                {
                    try { count = ProbeUtil.Managed(tracks).Count; }
                    catch (Exception ex) { if (lastRuntime != rt) Plugin.L.LogWarning("[Probe] enum failed on " + rt + ": " + ex.Message); count = -1; }
                }

                if (rt != lastRuntime || count != lastCount)
                {
                    lastRuntime = rt;
                    lastCount = count;
                    string es = "?"; try { es = GameMaster.Instance.eSceneType.ToString(); } catch { } Plugin.L.LogInfo($"[Probe] Tracks state: runtime={rt}, count={count}, scene={es}");
                }

                if (asList == null) return;

                if (!dumped && count > 0)
                {
                    dumped = true;
                    ProbeUtil.DumpList("INITIAL", asList);
                }

                if (!injected && Plugin.CfgInject.Value && count > 0)
                {
                    injected = true; injectedAtTick = tick; ProbeUtil.InjectClone(asList);
                }
            }
            catch (Exception e)
            {
                Plugin.L.LogError("[Probe] Update exc: " + e);
            }
        }
    }

    public static class ProbeUtil
    {
        public static ManualLogSource L => Plugin.L;

        public static string NativeClassName(Il2CppObjectBase o)
        {
            try
            {
                var cls = o.ObjectClass;
                var p = Il2CppInterop.Runtime.IL2CPP.il2cpp_class_get_name(cls);
                return System.Runtime.InteropServices.Marshal.PtrToStringAnsi(p) ?? "?";
            }
            catch (Exception e) { return "?" + e.GetType().Name; }
        }

        public static List<Track> Managed(TrackEnum tracks)
        {
            var res = new List<Track>();
            var ie = tracks.TryCast<Il2CppSystem.Collections.IEnumerable>();
            if (ie == null) { L.LogWarning("[Probe] Tracks does not implement IEnumerable"); return res; }
            var it = ie.GetEnumerator();
            while (it.MoveNext())
            {
                var o = it.Current;
                if (o == null || o.Pointer == IntPtr.Zero) continue;
                var tr = o.TryCast<Track>();
                if (tr != null && tr.Pointer != IntPtr.Zero) res.Add(tr);
            }
            return res;
        }

        public static string Describe(Track t)
        {
            if (t == null || t.Pointer == IntPtr.Zero) return "<null>";
            try
            {
                string dl = "";
                if (t.DifficultyLevels != null && t.DifficultyLevels.Pointer != IntPtr.Zero)
                {
                    var arr = t.DifficultyLevels;
                    var sb = new StringBuilder();
                    for (int i = 0; i < arr.Length; i++) { if (i > 0) sb.Append(","); sb.Append(arr[i]); }
                    dl = sb.ToString();
                }
                return $"ID={t.ID} Key='{t.TrackItemKey}' Title='{t.Title}' LocalizedTitle='{t.LocalizedTitle}' Suffix='{t.TitleSuffix}' Order='{t.OrderString}' State={t.ETrackState} VisualSet={t.PlayVisualPartsSetType} New={t.IsNew} Collab={t.IsCollaboration} Orig={t.IsOriginal} Diff={t.NormalDifficulty}/{t.HardDifficulty}/{t.ExtremDifficulty} Levels=[{dl}] Artist='{t.Artist}' DLC='{t.DLCKey}' CreatedTrick={t.CreatedAtTrick}";
            }
            catch (Exception e) { return "<describe failed: " + e + ">"; }
        }

        public static void DumpList(string tag, TrackList list)
        {
            try
            {
                int n = list.Count;
                L.LogInfo($"[Probe] {tag}: total {n}");
                for (int i = 0; i < n; i++)
                    L.LogInfo($"[Probe] {tag} #{i}: {Describe(list[i])}");
            }
            catch (Exception e) { L.LogError("[Probe] dump exc: " + e); }
        }

        public static bool InjectClone(TrackList list)
        {
            try
            {
                int n = list.Count;
                if (n == 0) { L.LogWarning("[Probe] no template track, skip inject"); return false; }
                Track template = list[0];

                // 多曲清单模式：按 songs_runtime.json 批量注入
                if (Plugin.Songs.Count > 0)
                {
                    // 自定义扩建槽位（3 槽起）借用了官方曲目轨：把被借位的官方曲目从选曲列表隐藏，
                    // 避免玩家点到原曲 key 时因 catalog 已被改名而报缺资源；恢复 2 槽部署后它们会原样回来。
                    var borrowed = new HashSet<string>();
                    foreach (var sd0 in Plugin.Songs)
                    {
                        if (sd0.slot > 2 && !string.IsNullOrEmpty(sd0.orig)) borrowed.Add(sd0.orig);
                    }
                    if (borrowed.Count > 0)
                    {
                        for (int i = list.Count - 1; i >= 0; i--)
                        {
                            try
                            {
                                var rt = list[i];
                                if (rt != null && rt.Pointer != IntPtr.Zero && borrowed.Contains(rt.TrackItemKey))
                                {
                                    L.LogInfo("[Probe] hide borrowed official track for expanded slot: " + rt.TrackItemKey);
                                    list.RemoveAt(i);
                                }
                            }
                            catch (Exception re) { L.LogWarning("[Probe] hide borrowed official failed: " + re.Message); }
                        }
                    }
                    int added = 0;
                    foreach (var sd in Plugin.Songs)
                    {
                        int pid = 990000 + sd.slot;
                        var o = BuildTrackJson(template, pid, sd.key, sd.title, sd.artist, sd.diff0, sd.diff1, "~songshop" + sd.slot.ToString("00"));
                        string json = o.ToString(Newtonsoft.Json.Formatting.None);
                        L.LogInfo("[Probe] song json = " + json);
                        var tr = new Track(JToken.Parse(json));
                        if (added == 0) Plugin.CloneTrack = tr;
                        list.Add(tr);
                        added++;
                        L.LogInfo("[Probe] INJECTED slot" + sd.slot + " " + sd.key + " title='" + sd.title + "' count now=" + list.Count);
                    }
                    Plugin.L.LogInfo("[Probe] manifest inject done: +" + added + " songs, total=" + list.Count);
                    return added > 0;
                }

                // 旧单曲克隆模式（兼容）
                string key = Plugin.CfgKey.Value;
                string title = Plugin.CfgTitle.Value;
                int newId = 990001;
                var one = BuildTrackJson(template, newId, key, title, "SongWorkshop", template.NormalDifficulty, template.HardDifficulty, template.OrderString);
                string json1 = one.ToString(Newtonsoft.Json.Formatting.None);
                L.LogInfo("[Probe] clone json = " + json1);

                var clone = new Track(JToken.Parse(json1));
                L.LogInfo("[Probe] clone created: " + Describe(clone));

                Plugin.CloneTrack = clone;
                list.Add(clone);
                L.LogInfo($"[Probe] INJECT ok via List.Add, count now={list.Count}");
                int m = list.Count;
                L.LogInfo($"[Probe] AFTER-INJECT last #{m - 1}: {Describe(list[m - 1])}");
                return true;
            }
            catch (Exception e)
            {
                L.LogError("[Probe] inject exc: " + e);
                return false;
            }
        }

        // 自制曲在选曲列表里默认走「未解锁」样式（整行压暗 + × 标记）：先强制 IsCanPlay=true，再让行控件 RefreshUI 重画成正常高亮。
        internal static int customRowRefreshLogged = 1;
        static List<ControlFreePlayListItem> _rowList = new List<ControlFreePlayListItem>();
        static int _rowListTick = -999;
        static void CollectRows(int tick, bool force = false)
        {
            if (!force && tick - _rowListTick < 90 && _rowList.Count > 0) return;
            _rowListTick = tick;
            _rowList.Clear();
            var arr = UnityEngine.Object.FindObjectsOfType(Il2CppInterop.Runtime.Il2CppType.Of<ControlFreePlayListItem>(), true);
            if (arr == null) return;
            for (int i = 0; i < arr.Length; i++)
            {
                var row = arr[i].TryCast<ControlFreePlayListItem>();
                if (row != null && row.Pointer != IntPtr.Zero) _rowList.Add(row);
            }
        }

        // 直接把克隆曲行套用可玩行的亮色样式（灰底变白底、暗字变深灰字、隐藏锁定遮罩）
        static bool ApplyBrightRow(ControlFreePlayListItem row)
        {
            try
            {
                var ft = row.currentFreePlayTrack;
                if (ft == null || ft.Pointer == IntPtr.Zero) return false;
                var tr = ft.Track;
                if (tr == null || tr.Pointer == IntPtr.Zero) return false;
                string k = tr.TrackItemKey;
                if (string.IsNullOrEmpty(k)) return false;
                if (!Plugin.SongByKey.ContainsKey(k) && k != Plugin.CfgKey.Value) return false;
                if (!ft.IsCanPlay) { try { ft.IsCanPlay = true; } catch { } }
                row.TMPUITitle.color = new Color(0.270f, 0.240f, 0.230f, 1f);
                row.TMPUIArtist.color = new Color(0.480f, 0.440f, 0.420f, 1f);
                row.ImageBox.color = Color.white;
                row.ImageThumbnail.color = Color.white;
                try { if (row.ImageLampNormal != null) row.ImageLampNormal.gameObject.SetActive(false); } catch { }
                try { if (row.ImageLampHard != null) row.ImageLampHard.gameObject.SetActive(false); } catch { }
                try { if (row.ImageLampExtreme != null) row.ImageLampExtreme.gameObject.SetActive(false); } catch { }
                if (row.RectHideStoryThumbnail != null)
                {
                    var hideGo = row.RectHideStoryThumbnail.gameObject;
                    if (hideGo.activeInHierarchy || hideGo.activeSelf) hideGo.SetActive(false);
                }
                // 实际的可见行视觉在 Scroll View 内容克隆体里：从 ImageBox 往上找到 RECT.mainRoot 再关掉它的 RECT.hide 遮罩（叉号+暗层）
                try
                {
                    var vb = row.ImageBox.transform;
                    var vroot = vb != null ? vb.parent : null;
                    if (vroot != null)
                    {
                        var vhide = vroot.Find("RECT.hide");
                        if (vhide != null && vhide.gameObject.activeSelf)
                        {
                            vhide.gameObject.SetActive(false);
                        }
                        if (vhide != null)
                        {
                            var vd = vhide.Find("UIImgDark");
                            if (vd != null && vd.gameObject.activeSelf) vd.gameObject.SetActive(false);
                        }
                    }
                }
                catch { }
                row.ButtonSelf.interactable = true;
                return true;
            }
            catch { return false; }
        }

        // 每帧（LateUpdate）压住游戏对「未解锁」样式的重绘，保证选曲列表里自制曲始终高亮且可点
        public static void EnforceCustomRowStyle(int tick)
        {
            try
            {
                CollectRows(tick);
                int n = 0;
                for (int i = 0; i < _rowList.Count; i++)
                {
                    var row = _rowList[i];
                    if (row == null || row.Pointer == IntPtr.Zero) continue;
                    if (!row.gameObject.activeInHierarchy) continue;
                    if (ApplyBrightRow(row)) n++;
                }
                if (n > 0 && customRowRefreshLogged < 3)
                {
                    customRowRefreshLogged++;
                    L.LogInfo("[Probe] EnforceCustomRowStyle bright rows=" + n);
                }
            }
            catch { }
        }

        public static void RefreshCustomTrackRows()
        {
            try
            {
                CollectRows(0, true);
                int changed = 0;
                for (int i = 0; i < _rowList.Count; i++)
                {
                    if (ApplyBrightRow(_rowList[i])) changed++;
                }
                if (changed > 0 && customRowRefreshLogged < 3)
                {
                    customRowRefreshLogged++;
                    L.LogInfo("[Probe] RefreshCustomTrackRows bright=" + changed);
                }
            }
            catch (Exception e) { if (customRowRefreshLogged < 3) L.LogWarning("[Probe] RefreshCustomTrackRows exc: " + e.Message); }
        }

        internal static int lastCustomRowRefreshTick = -1;
        internal static void TickCustomRowRefresh(int tick)
        {
            if (!Plugin.FreePlayReady) return;
            if (tick - lastCustomRowRefreshTick < 45) return;
            lastCustomRowRefreshTick = tick;
            RefreshCustomTrackRows();
        }

        static JObject BuildTrackJson(Track template, int newId, string key, string title, string artist, int diff0, int diff1, string order)
        {
            // 官方 /api/initialinfo 真实字段结构（camelCase）：
            // pk, trackItemKey, title, localizedTitle, titleSuffix, orderString, artist, state,
            // difficulty0/1/2, playVisualPartsSetType, new, collaboration, original, clientVersion, createdAt, updatedAt
            var o = new JObject();
            o["pk"] = newId;
            o["trackItemKey"] = key;
            o["title"] = title;
            o["localizedTitle"] = "";
            o["titleSuffix"] = "";
            o["orderString"] = order;
            o["artist"] = artist;
            o["state"] = (int)template.ETrackState;
            o["difficulty0"] = diff0;
            o["difficulty1"] = diff1;
            o["difficulty2"] = 0;
            o["playVisualPartsSetType"] = template.PlayVisualPartsSetType;
            o["new"] = 0;
            o["collaboration"] = 0;
            o["original"] = 1;
            o["clientVersion"] = 0;
            o["createdAt"] = "2025-11-23T15:00:00.000Z";
            o["updatedAt"] = JValue.CreateNull();
            return o;
        }
    }

    [HarmonyPatch(typeof(FreePlayUIScene), nameof(FreePlayUIScene.RefreshTrackUI))]
    public static class PatchRefreshTrackUI
    {
        private static void Postfix()
        {
            try
            {
                var u = GameBase.Global.User;
                if (u == null || u.Pointer == IntPtr.Zero) { Plugin.L.LogInfo("[Patch] RefreshTrackUI (user null)"); return; }
                var tr = u.Tracks;
                string info = "null";
                if (tr != null && tr.Pointer != IntPtr.Zero)
                {
                    var l = tr.TryCast<TrackList>();
                    info = l != null ? $"List<Track> count={l.Count}" : ProbeUtil.NativeClassName(tr);
                }
                Plugin.L.LogInfo($"[Patch] RefreshTrackUI, User.Tracks: {info}");
            }
            catch (Exception e) { Plugin.L.LogError("[Patch] RefreshTrackUI exc: " + e); }
        }
    }

    [HarmonyPatch(typeof(KalpaCosmicSymphony.UI.ControlFreePlayScrollView), "InitFreePlayAsync")]
    public static class PatchInitFreePlayAsync
    {
        private static void Prefix(int __0)
        {
            Plugin.L.LogInfo($"[Patch] ControlFreePlayScrollView.InitFreePlayAsync arg={__0}");
        }
    }

    [HarmonyPatch(typeof(GameMaster), "GoFreePlay")]
    public static class PatchGoFreePlay
    {
        private static void Prefix(Track track)
        {
            Plugin.L.LogInfo("[Patch] GameMaster.GoFreePlay track: " + ProbeUtil.Describe(track));
        }
    }

    [HarmonyPatch(typeof(StageMapLoader), "LoadMap", new Type[] { typeof(string), typeof(int), typeof(ICharacterController), typeof(ISoundController), typeof(IIngameUIController), typeof(IFlowController), typeof(IEffectController), typeof(IStageCameraController), typeof(Il2CppSystem.Action<Il2CppSystem.Collections.Generic.List<PartLoadResult>>) })]
    public static class PatchLoadMapFree
    {
        private static void Prefix(StageMapLoader __instance, string __0, int __1)
        {
            Plugin.L.LogInfo("[Patch] StageMapLoader.LoadMap(freePlay) key='" + __0 + "' difficulty=" + __1);
            try { if (!string.IsNullOrEmpty(__0)) { Plugin.PendingStageKey = __0; Plugin.CurrentStageKey = __0; } } catch { }
            try {
                var d = __instance.themeDictionary;
                if (d == null) Plugin.L.LogInfo("[Patch] themeDictionary=null");
                else {
                    var sb = new System.Text.StringBuilder();
                    try {
                        var ks = d.Keys;
                        foreach (var k in ks) sb.Append(k).Append(" | ");
                    } catch (Exception e0) { sb.Append("iterErr:" + e0.Message); }
                    Plugin.L.LogInfo("[Patch] themeDictionary count=" + d.Count + " keys=[" + sb.ToString() + "]");
                }
            } catch (Exception ex) { Plugin.L.LogWarning("[Patch] dump themeDictionary exc " + ex.Message); }
        }
    }

    [HarmonyPatch(typeof(StageMapLoader), "_CreateThemeSegments")]
    public static class PatchCreateThemeSegments
    {
        private static void Prefix(object[] __args)
        {
            try { Plugin.L.LogInfo("[Patch] _CreateThemeSegments themeChangesType=" + (__args != null && __args.Length > 0 && __args[0] != null ? __args[0].GetType().Name : "null") + " endOfTrackTime=" + (__args != null && __args.Length > 1 ? Convert.ToSingle(__args[1]).ToString("0.00") : "?")); }
            catch (Exception e) { Plugin.L.LogWarning("[Patch] _CreateThemeSegments prefix exc " + e.Message); }
        }
        private static void Postfix(StageMapLoader __instance, Il2CppSystem.Collections.Generic.List<ThemeSegment> __result)
        {
            try
            {
                try {
                    var d = __instance != null ? __instance.themeDictionary : null;
                    if (d == null) Plugin.L.LogInfo("[Patch] themeDictionary(post)=null");
                    else {
                        var sb = new System.Text.StringBuilder();
                        try { var ks = d.Keys; foreach (var k in ks) sb.Append(k).Append(" | "); } catch (Exception e0) { sb.Append("iterErr:" + e0.Message); }
                        Plugin.L.LogInfo("[Patch] themeDictionary(post) count=" + d.Count + " keys=[" + sb.ToString() + "]");
                    }
                } catch (Exception eD) { Plugin.L.LogWarning("[Patch] themeDictionary(post) exc " + eD.Message); }
                int c = (__result != null) ? __result.Count : -1;
                string s = "";
                for (int i = 0; __result != null && i < c; i++) { var g = __result[i]; if (g != null) s += " [" + i + "] " + g.StartTime.ToString("0.0") + "~" + g.EndTime.ToString("0.0") + " " + g.ThemeType + " inst=" + (g.ThemeInstance != null ? g.ThemeInstance.name : "null") + ";"; }
                Plugin.L.LogInfo("[Patch] _CreateThemeSegments -> count=" + c + s);
            }
            catch (Exception e) { Plugin.L.LogWarning("[Patch] _CreateThemeSegments postfix exc " + e.Message); }
        }
    }

    [HarmonyPatch(typeof(StageMapLoader), "_GetEndOfTrack")]
    public static class PatchGetEndOfTrack
    {
        private static void Prefix(LioraPlayDataReader __0)
        {
            try
            {
                int cnt = __0.Count();
                var l502 = __0.GetListOfCertainFormatType(502);
                string ts = "";
                if (l502 != null) for (int i = 0; i < l502.Count && i < 4; i++) { var d0 = l502[i]; if (d0 != null) ts += " " + d0.fTimePlay.ToString("0.00") + "/idx" + d0.iFormatDataIndex; }
                Plugin.L.LogInfo("[Patch] _GetEndOfTrack prefix readerCount=" + cnt + " type502=" + (l502 != null ? l502.Count : -1) + ts);
            }
            catch (Exception e) { Plugin.L.LogWarning("[Patch] _GetEndOfTrack prefix exc " + e.Message); }
        }
        private static void Postfix(StageMapLoader __instance, float __result)
        {
            try { Plugin.L.LogInfo("[Patch] _GetEndOfTrack -> " + __result.ToString("0.00")); } catch { }
        }
    }

    [HarmonyPatch(typeof(StageMapLoader), "_GetLastEventTime")]
    public static class PatchGetLastEventTime
    {
        private static void Postfix(StageMapLoader __instance, float __result)
        {
            try { Plugin.L.LogInfo("[Patch] _GetLastEventTime -> " + __result.ToString("0.00")); } catch { }
        }
    }

    [HarmonyPatch(typeof(StageMapLoader), "LoadFreePlay")]
    public static class PatchLoadFreePlay
    {
        private static void Prefix(StageMapLoader __instance, ref string __0, int __1)
        {
            string orig = __0;
            string nn = Plugin.MapAssetKey(__0);
            if (nn != __0)
            {
                __0 = nn;
                Plugin.L.LogInfo("[Patch] StageMapLoader.LoadFreePlay remap '" + orig + "' -> '" + nn + "' difficulty=" + __1);
            }
            else Plugin.L.LogInfo("[Patch] StageMapLoader.LoadFreePlay key='" + orig + "' difficulty=" + __1);
            try {
                var d = __instance.themeDictionary;
                if (d == null) Plugin.L.LogInfo("[Patch] themeDictionary=null");
                else {
                    var sb = new System.Text.StringBuilder();
                    try { foreach (var kv in d) sb.Append(kv.Key).Append(" | "); } catch (Exception e0) { sb.Append("iterErr:" + e0.Message); }
                    Plugin.L.LogInfo("[Patch] themeDictionary count=" + d.Count + " keys=[" + sb.ToString() + "]");
                    try {
                        var ks = d.Keys;
                        var sb2 = new System.Text.StringBuilder();
                        foreach (var k in ks) sb2.Append(k).Append(" | ");
                        Plugin.L.LogInfo("[Patch] themeDictionary Keys=[" + sb2.ToString() + "]");
                    } catch (Exception e1) { Plugin.L.LogWarning("[Patch] Keys iter exc " + e1.Message); }
                }
            } catch (Exception ex) { Plugin.L.LogWarning("[Patch] dump themeDictionary exc " + ex.Message); }
        }
    }

    [HarmonyPatch(typeof(FreePlayUIScene), "ActionScrollEnd")]
    public static class PatchActionScrollEnd
    {
        private static void Prefix(FreePlayUIScene __instance, ControlFreePlayListItem __0)
        {
            try
            {
                string k = "?"; int idx = -1;
                if (__0 != null && __0.Pointer != IntPtr.Zero)
                {
                    idx = __0.index;
                    var ft = __0.currentFreePlayTrack;
                    var tr = (ft != null && ft.Pointer != IntPtr.Zero) ? ft.Track : null;
                    if (tr != null && tr.Pointer != IntPtr.Zero) k = tr.TrackItemKey;
                }
                Plugin.L.LogInfo("[Patch] ActionScrollEnd item=" + k + " idx=" + idx + " argNull=" + (__0 == null));
            }
            catch (Exception e) { Plugin.L.LogWarning("[Patch] ActionScrollEnd log exc: " + e.Message); }
        }
    }
    [HarmonyPatch(typeof(FreePlayUIScene), "ActionScrollTic")]
    public static class PatchActionScrollTic
    {
        private static void Prefix(ControlFreePlayListItem __0)
        {
            try
            {
                string k = "?"; int idx = -1;
                if (__0 != null && __0.Pointer != IntPtr.Zero)
                {
                    idx = __0.index;
                    var ft = __0.currentFreePlayTrack;
                    var tr = (ft != null && ft.Pointer != IntPtr.Zero) ? ft.Track : null;
                    if (tr != null && tr.Pointer != IntPtr.Zero) k = tr.TrackItemKey;
                }
                Plugin.L.LogInfo("[Patch] ActionScrollTic item=" + k + " idx=" + idx);
            }
            catch { }
        }
    }
    [HarmonyPatch(typeof(ControlFreePlayTrackInfo), "GetLockType")]
    public static class PatchGetLockType
    {
        private static void Postfix(ControlFreePlayTrackInfo __instance, ref FreePlayTrackLockType __result)
        {
            try
            {
                if (__instance == null || __instance.Pointer == IntPtr.Zero) return;
                var ft = __instance.currentFreePlayTrack;
                if (ft == null || ft.Pointer == IntPtr.Zero) return;
                var tr = ft.Track;
                if (tr == null || tr.Pointer == IntPtr.Zero) return;
                string k = tr.TrackItemKey;
                if (!string.IsNullOrEmpty(k) && (Plugin.SongByKey.ContainsKey(k) || k == Plugin.CfgKey.Value))
                {
                    if (__result != FreePlayTrackLockType.NONE)
                    {
                        Plugin.L.LogInfo("[Patch] GetLockType forced NONE for '" + k + "' (was " + __result + ")");
                        __result = FreePlayTrackLockType.NONE;
                    }
                }
            }
            catch (Exception e) { Plugin.L.LogWarning("[Patch] GetLockType exc: " + e.Message); }
        }
    }

    [HarmonyPatch(typeof(ItemUnlockHelper), "GetUnlockDescription")]
    public static class PatchGetUnlockDescription
    {
        private static void Prefix(ref string __0)
        {
            try
            {
                string orig;
                if (!string.IsNullOrEmpty(__0) && Plugin.New2Orig.TryGetValue(__0, out orig))
                {
                    Plugin.L.LogInfo("[Patch] GetUnlockDescription remap '" + __0 + "' -> '" + orig + "'");
                    __0 = orig;
                }
            }
            catch { }
        }
    }
    [HarmonyPatch(typeof(TrackCoverManager), "GetTrackCover")]
    public static class PatchGetTrackCoverLog
    {
        // 自制曲：直接返回自定封面 sprite 并跳过原方法 —— 新槽位（theaterdoll/test）在 catalog 里本就没有 trackcover 键，
        // 不能让原方法去 Addressables 找一个不存在的资源。官方曲：原样走原逻辑（原 key 还在，不做任何映射）。
        private static bool Prefix(string __0, ref Sprite __result)
        {
            try
            {
                string ck = Plugin.CoverKeyOf(__0);
                if (ck != null)
                {
                    Sprite sp = Plugin.GetCustomCoverSprite(ck, false);
                    if (sp != null) { __result = sp; Plugin.L.LogInfo("[Cover] GetTrackCover override '" + __0 + "'"); return false; }
                }
                Plugin.L.LogInfo("[Patch] TrackCoverManager.GetTrackCover arg='" + __0 + "'");
            }
            catch { }
            return true;
        }
    }
    [HarmonyPatch(typeof(TrackCoverManager), nameof(TrackCoverManager.LoadTrackCover))]
    public static class PatchLoadTrackCover
    {
        private static bool Prefix(ref string __0)
        {
            try
            {
                string ck = Plugin.CoverKeyOf(__0);
                if (ck != null && Plugin.GetCustomCoverSprite(ck, false) != null)
                {
                    Plugin.L.LogInfo("[Cover] LoadTrackCover skipped (use custom) '" + __0 + "'");
                    return false;
                }
            }
            catch { }
            try
            {
                Plugin.L.LogInfo("[Patch] TrackCoverManager.LoadTrackCover filename='" + __0 + "'");
            }
            catch { }
            return true;
        }
    }
    [HarmonyPatch(typeof(Track), MethodType.Constructor, new Type[] { typeof(JToken) })]
    public static class PatchTrackCtor
    {
        private static bool logged;
        private static void Prefix(JToken __0)
        {
            if (logged || __0 == null) return;
            logged = true;
            try { Plugin.L.LogInfo("[Probe] Track ctor JSON sample: " + __0.ToString()); }
            catch (Exception e) { Plugin.L.LogWarning("[Probe] ctor json log fail: " + e.Message); }
        }
    }

    [HarmonyPatch(typeof(GameBase.WebResponse), "get_BodyText")]
    public static class PatchWebBody
    {
        private static bool saved;
        private static void Postfix(string __result)
        {
            try
            {
                if (saved || string.IsNullOrEmpty(__result) || __result.Length < 500) return;
                if (__result.Contains("TrackItemKey"))
                {
                    saved = true;
                    System.IO.File.WriteAllText(System.IO.Path.Combine(System.IO.Path.GetTempPath(), "nientum_probe_resp_body.txt"), __result);
                    Plugin.L.LogInfo("[Probe] saved WebResponse.BodyText len=" + __result.Length);
                }
            }
            catch (Exception e) { Plugin.L.LogError("[Probe] web body save fail: " + e.Message); }
        }
    }

    public static class Resp
    {
        public static bool saved;
        public static void Try(JToken t, string src)
        {
            try
            {
                if (saved || t == null) return;
                string s = t.ToString();
                if (s.Contains("TrackItemKey"))
                {
                    saved = true;
                    System.IO.File.WriteAllText(System.IO.Path.Combine(System.IO.Path.GetTempPath(), "nientum_probe_resp_" + src + ".txt"), s);
                    Plugin.L.LogInfo($"[Probe] saved resp_{src} len={s.Length}");
                }
            }
            catch (Exception e) { Plugin.L.LogError("[Probe] resp save fail (" + src + "): " + e.Message); }
        }
    }

    [HarmonyPatch(typeof(GameBase.WebResponse), "get_BodyJson")]
    public static class PatchWebJson
    {
        private static void Postfix(JToken __result) => Resp.Try(__result, "bodyjson");
    }

    [HarmonyPatch(typeof(GameBase.WebResponse), "get_Data")]
    public static class PatchWebData
    {
        private static void Postfix(JToken __result) => Resp.Try(__result, "data");
    }

    [HarmonyPatch(typeof(GameBase.WebResponse), "get_Item")]
    public static class PatchWebItem
    {
        private static void Postfix(JToken __result) => Resp.Try(__result, "item");
    }

    [HarmonyPatch(typeof(GameBase.WebResponse), "get_json")]
    public static class PatchWebJsonLower
    {
        private static void Postfix(JToken __result) => Resp.Try(__result, "json");
    }

    [HarmonyPatch(typeof(GameBase.User), "GetTrackAsync")]
    public static class PatchGetTrackAsync
    {
        private static void Prefix() { Plugin.L.LogInfo("[Patch] User.GetTrackAsync called"); }
    }

    [HarmonyPatch(typeof(Nientum.Api.ApiGetTracks), "Finished")]
    public static class PatchApiGetTracksFinished
    {
        private static void Prefix() { Plugin.L.LogInfo("[Patch] ApiGetTracks.Finished called"); }
    }

    [HarmonyPatch(typeof(Nientum.Api.ApiGetTracks), "set_Tracks")]
    public static class PatchApiGetTracksSet
    {
        private static void Prefix(TrackEnum __0)
        {
            try
            {
                string info = (__0 == null || __0.Pointer == IntPtr.Zero) ? "null" : ProbeUtil.NativeClassName(__0);
                Plugin.L.LogInfo($"[Patch] ApiGetTracks.set_Tracks: {info}");
            }
            catch (Exception e) { Plugin.L.LogWarning("[Patch] set_Tracks log fail: " + e.Message); }
        }
    }

    [HarmonyPatch(typeof(GameBase.User), "UpdateInitialInfo")]
    public static class PatchUpdateInitialInfo
    {
        private static void Prefix() { Plugin.L.LogInfo("[Patch] User.UpdateInitialInfo called"); }
    }

    [HarmonyPatch(typeof(GameBase.User), "RefreshInitialInfoQuietly")]
    public static class PatchRefreshInitialInfoQuietly
    {
        private static void Prefix() { Plugin.L.LogInfo("[Patch] User.RefreshInitialInfoQuietly called"); }
    }

    [HarmonyPatch(typeof(Nientum.Api.ApiGetInitialInfo), "set_Tracks")]
    public static class PatchApiInitialSetTracks
    {
        private static void Prefix(TrackEnum __0)
        {
            try
            {
                string info = (__0 == null || __0.Pointer == IntPtr.Zero) ? "null" : ProbeUtil.NativeClassName(__0);
                Plugin.L.LogInfo($"[Patch] ApiGetInitialInfo.set_Tracks: {info}");
            }
            catch (Exception e) { Plugin.L.LogWarning("[Patch] Initial set_Tracks log fail: " + e.Message); }
        }
    }

    [HarmonyPatch(typeof(GameBase.WebResponse), "set_Data")]
    public static class PatchWebDataSet
    {
        private static void Prefix(JToken __0) => Resp.Try(__0, "setdata");
    }

    [HarmonyPatch(typeof(GameBase.WebResponse), "set_json")]
    public static class PatchWebJsonSet
    {
        private static void Prefix(JToken __0) => Resp.Try(__0, "setjson");
    }

    [HarmonyPatch(typeof(GameBase.WebRequest), "Send")]
    public static class PatchWebSend
    {
        private static void Prefix(GameBase.WebRequest __instance)
        {
            try
            {
                string url = "?"; try { url = __instance.Url; } catch { }
                string tok = ""; try { var t = __instance.userToken; tok = string.IsNullOrEmpty(t) ? "" : t.Substring(0, Math.Min(10, t.Length)) + "...(len " + t.Length + ")"; } catch (Exception ex) { tok = "<" + ex.GetType().Name + ">"; }
                string hdr = ""; try { var d = __instance.extraHeaders; if (d != null) { var it = d.GetEnumerator(); while (it.MoveNext()) { var kv = it.Current; hdr += kv.Key + "=" + kv.Value + "; "; } } } catch (Exception ex) { hdr = "<" + ex.GetType().Name + ">"; }
                Plugin.L.LogInfo($"[Patch] WebRequest.Send url={url} token={tok} headers=[{hdr}]");
                try { if (url.Contains("initialinfo")) Plugin.TrackedReq = __instance; } catch { }
                try { var uw = __instance.CreateUnityWebRequest(); if (uw != null && uw.Pointer != IntPtr.Zero) { Plugin.L.LogInfo("[Patch] createUWR url=" + uw.url); } } catch (Exception ex) { Plugin.L.LogWarning("[Patch] createUWR ex: " + ex.Message); }
            }
            catch (Exception e) { Plugin.L.LogWarning("[Patch] WebSend log fail: " + e.Message); }
        }
    }

    [HarmonyPatch(typeof(GameBase.WebRequest), "UpdateDefaultResponse")]
    public static class PatchUpdateDefaultResponse
    {
        private static void Postfix(GameBase.WebRequest __instance)
        {
            try
            {
                var r = __instance.Response;
                if (r == null || r.Pointer == IntPtr.Zero) { Plugin.L.LogInfo("[Patch] UpdateDefaultResponse: response null"); return; }
                string body = "?"; try { body = r.BodyText; } catch (Exception ex) { body = "<" + ex.GetType().Name + ">"; }
                if (body == null) body = "null";
                Plugin.L.LogInfo($"[Patch] UpdateDefaultResponse: bodyLen={(body.Length > 0 && body[0] == '<' ? body : body.Length.ToString())} head={(body.Length > 0 && body[0] != '<' ? body.Substring(0, Math.Min(120, body.Length)) : "")}");
            }
            catch (Exception e) { Plugin.L.LogWarning("[Patch] UpdateDefaultResponse log fail: " + e.Message); }
        }
    }

    [HarmonyPatch(typeof(GameBase.User), "set_Tracks")]
    public static class PatchUserSetTracks
    {
        private static void Prefix(TrackEnum __0)
        {
            try { Plugin.L.LogInfo("[Patch] User.set_Tracks called: " + ((__0 == null || __0.Pointer == IntPtr.Zero) ? "null" : ProbeUtil.NativeClassName(__0))); }
            catch (Exception e) { Plugin.L.LogWarning("[Patch] UserSetTracks log fail: " + e.Message); }
        }
    }

    [HarmonyPatch(typeof(QGCore.GameMasterBase), "PushScene")]
    public static class PatchPushScene
    {
        private static void Prefix(string __0, float __1) { Plugin.L.LogInfo($"[Patch] GameMasterBase.PushScene address='{__0}' delay={__1}"); }
        private static void Postfix() { Plugin.L.LogInfo("[Patch] PushScene done"); }
    }

    [HarmonyPatch(typeof(KalpaCosmicSymphony.UI.ControlFreePlayScrollView), "InitFreePlayTrack")]
    public static class PatchInitFreePlayTrack
    {
        private static void Prefix() { Plugin.L.LogInfo("[Patch] ControlFreePlayScrollView.InitFreePlayTrack called"); }
    }

    [HarmonyPatch(typeof(KalpaCosmicSymphony.UI.ControlFreePlayScrollView), "SetFilterAndSort")]
    public static class PatchSetFilterAndSort
    {
        private static void Prefix() { Plugin.L.LogInfo("[Patch] ControlFreePlayScrollView.SetFilterAndSort called"); Plugin.FreePlayReady = true; }
    }

    [HarmonyPatch(typeof(FreePlayUIScene), "OnInitialize")]
    public static class PatchFreePlayUIOnInitialize
    {
        private static void Prefix() { Plugin.L.LogInfo("[Patch] FreePlayUIScene.OnInitialize called"); }
    }

    [HarmonyPatch(typeof(FreePlayUIScene), "InitUI")]
    public static class PatchFreePlayUIInitUI
    {
        private static void Prefix() { Plugin.L.LogInfo("[Patch] FreePlayUIScene.InitUI called"); Plugin.FreePlayReady = true; }
    }

    [HarmonyPatch(typeof(FreePlayScene), "OnSceneInitialize")]
    public static class PatchFPSceneInit
    {
        private static void Prefix() { Plugin.L.LogInfo("[Patch] FreePlayScene.OnSceneInitialize"); }
    }

    [HarmonyPatch(typeof(FreePlayScene), "OnBeforeUISceneInitialize")]
    public static class PatchFPSceneBeforeUI
    {
        private static void Prefix() { Plugin.L.LogInfo("[Patch] FreePlayScene.OnBeforeUISceneInitialize"); }
    }

    [HarmonyPatch(typeof(IngameScene), "LoadFreePlay")]
    public static class PatchIngameLoadFreePlay
    {
        private static void Prefix()
        {
            Plugin.L.LogInfo("[Patch] IngameScene.LoadFreePlay called");
            try { AudioOverride.ResetForNewBGM(); } catch { }
        }
        private static void Postfix()
        {
            Plugin.L.LogInfo("[Patch] IngameScene.LoadFreePlay postfix");
            Plugin.StageDiagPending = true;
            Plugin.StageDiagAtFrame = UnityEngine.Time.frameCount + 180;
        }
    }

    [HarmonyPatch(typeof(FreePlayUIScene), "GameStartProcess")]
    public static class PatchGameStartProcess
    {
        private static void Prefix() { Plugin.L.LogInfo("[Patch] FreePlayUIScene.GameStartProcess called"); }
    }

    [HarmonyPatch(typeof(FreePlayUIScene), "GameStart")]
    public static class PatchGameStart
    {
        private static void Prefix() { Plugin.L.LogInfo("[Patch] FreePlayUIScene.GameStart called"); }
    }

    [HarmonyPatch(typeof(TrackCoverManager), "GetTrackThumbnail")]
    public static class PatchGetTrackThumbnail
    {
        // 自制曲：列表缩略图直接返回方形自定 sprite（新槽位在 catalog 里没有 trackthumbnail 键，必须跳过原 SpriteAtlas 字典查找）。
        // 官方曲：原样走原逻辑（官方键全部还原，不需要任何 remap）。
        private static bool Prefix(ref string __0, ref Sprite __result)
        {
            try
            {
                if (string.IsNullOrEmpty(__0)) return true;
                string ck = Plugin.CoverKeyOf(__0);
                if (ck != null)
                {
                    Sprite sp = Plugin.GetCustomCoverSprite(ck, true);
                    if (sp != null) { __result = sp; Plugin.L.LogInfo("[Cover] GetTrackThumbnail override '" + __0 + "'"); return false; }
                }
            }
            catch { }
            return true;
        }
    }

    [HarmonyPatch(typeof(SoundManager), "PlayPreviewSound")]
    public static class PatchPreviewSound
    {
        // 只停「正在播的官方试听实例」并清掉 previewName，不调用原版 StopPreviewSound()（避免副作用影响后续官方试听事件查找）
        static void StopOfficialPreviewSoft(SoundManager sm)
        {
            try
            {
                var arr = sm.previewInstance;
                if (arr != null)
                {
                    for (int i = 0; i < arr.Length; i++)
                    {
                        try
                        {
                            FMOD.Studio.PLAYBACK_STATE st;
                            arr[i].getPlaybackState(out st);
                            if (st == FMOD.Studio.PLAYBACK_STATE.PLAYING || st == FMOD.Studio.PLAYBACK_STATE.STARTING || st == FMOD.Studio.PLAYBACK_STATE.SUSTAINING)
                            {
                                var r = arr[i].stop(FMOD.Studio.STOP_MODE.IMMEDIATE);
                                Plugin.L.LogInfo("[Preview] soft stop instance[" + i + "] state=" + st + " res=" + r);
                            }
                        }
                        catch (Exception e1) { Plugin.L.LogWarning("[Preview] soft stop instance[" + i + "] exc: " + e1.Message); }
                    }
                }
                try { sm.previewName = ""; } catch { }
            }
            catch (Exception e) { Plugin.L.LogWarning("[Preview] StopOfficialPreviewSoft exc: " + e.Message); }
        }

        // 自制曲：先停掉官方正在播的试听，再用 FMOD Core 播它自己的 audio（前 20 秒）当试听，
        // 跳过官方预览事件；其它曲目：停掉自制曲试听，原样走官方试听。
        private static bool Prefix(SoundManager __instance, ref string __0)
        {
            try
            {
                Plugin.SongDef sd0;
                if (!string.IsNullOrEmpty(__0) && Plugin.SongByKey.TryGetValue(__0, out sd0))
                {
                    if (!string.IsNullOrEmpty(sd0.audio) && System.IO.File.Exists(sd0.audio))
                    {
                        // 自制曲：直接停掉正在播的官方试听实例（不调用原版 StopPreviewSound()，它有副作用会让后续官方试听事件查不到而静音），
                        // 再用 FMOD Core 播自制曲自己的 audio（前 20 秒）当试听，跳过原版方法。
                        try { if (__instance != null && __instance.Pointer != IntPtr.Zero) StopOfficialPreviewSoft(__instance); }
                        catch (Exception pe) { Plugin.L.LogWarning("[Preview] stop official preview exc: " + pe.Message); }
                        Plugin.L.LogInfo("[Preview] custom preview for '" + __0 + "' -> " + sd0.audio);
                        AudioOverride.PreviewStart(sd0.audio);
                        return false; // 跳过官方方法（官方没有这首曲的 MUSIC_PREVIEW 事件）
                    }
                    AudioOverride.PreviewStop();
                    return true;
                }
                // 官方曲：停掉自制曲的 FMOD Core 试听，原样走官方试听
                AudioOverride.PreviewStop();
                return true;
            }
            catch { return true; }
        }
    }

    [HarmonyPatch(typeof(StageSoundController), "SetBGM")]
    public static class PatchSetBGM
    {
        private static void Prefix(ref string bgmName, Il2CppSystem.Collections.Generic.List<float> partEndTimes)
        {
            int n = -1; try { n = partEndTimes == null ? -1 : partEndTimes.Count; } catch { }
            Plugin.L.LogInfo("[Patch] StageSoundController.SetBGM bgmName='" + bgmName + "' parts=" + n);
            try { AudioOverride.ResetForNewBGM(); } catch { }
            try { AudioOverride.PreviewStop(); } catch { }
            try
            {
                if (string.IsNullOrEmpty(bgmName)) return;
                Plugin.CurrentStageKey = bgmName; // 原始 key（track.sw*）→ AudioOverride 用它找自制曲 audio
                if (Plugin.SongByKey.ContainsKey(bgmName)) Plugin.StageDiagAtFrame = UnityEngine.Time.frameCount + 300;
                if (Plugin.SongByKey.ContainsKey(bgmName))
                {
                    // 自制曲没有自己的 FMOD 事件：借用官方 Lucky Coaster 的事件当「舞台时钟」
                    // （AudioOverride.Tick 会把官方事件音量压到 0，再按它的 timeline 对齐播自制曲音频）
                    Plugin.L.LogInfo("[Patch] SetBGM remap '" + bgmName + "' -> 'track.luckycoaster' (FMOD event proxy)");
                    bgmName = "track.luckycoaster";
                }
                else
                {
                    string key = Plugin.CfgKey.Value;
                    if (!string.IsNullOrEmpty(key) && bgmName == key && key != "track.luckycoaster")
                    {
                        Plugin.L.LogInfo("[Patch] SetBGM remap '" + bgmName + "' -> 'track.luckycoaster' (FMOD event proxy)");
                        bgmName = "track.luckycoaster";
                    }
                }
            }
            catch { }
        }
    }

    [HarmonyPatch(typeof(StageSoundController), "LoadBGM")]
    public static class PatchLoadBGM
    {
        private static void Prefix(string path) { Plugin.L.LogInfo("[Patch] StageSoundController.LoadBGM path='" + path + "'"); }
    }

    [HarmonyPatch(typeof(StageSoundController), "PlayBGM")]
    public static class PatchPlayBGM
    {
        private static bool Prefix()
        {
            bool skip = false;
            try { skip = Plugin.CfgSkipBgm.Value; } catch { }
            Plugin.L.LogInfo("[Patch] StageSoundController.PlayBGM skip=" + skip);
            return !skip; // false => 跳过原方法
        }
        private static void Postfix() { Plugin.L.LogInfo("[Patch] StageSoundController.PlayBGM done"); }
    }

    [HarmonyPatch(typeof(StageSoundController), "PlayTrackSound")]
    public static class PatchPlayTrackSound
    {
        private static void Prefix(int index, float startTime, bool shouldStartPlayBGM, bool isGoToNextPartInMiddle)
        {
            Plugin.L.LogInfo("[Patch] StageSoundController.PlayTrackSound index=" + index + " start=" + startTime + " startBgm=" + shouldStartPlayBGM + " nextPart=" + isGoToNextPartInMiddle);
        }
    }

    [HarmonyPatch(typeof(StageSoundController), "StopCurrentBGM")]
    public static class PatchStopCurrentBGM
    {
        private static void Prefix()
        {
            Plugin.L.LogInfo("[Patch] StageSoundController.StopCurrentBGM");
            try { AudioOverride.ResetForNewBGM(); } catch { }
        }
    }

    // ---- 长曲扩展时钟：借用官方 FMOD 事件播完后，把 IngameScene 的时间改成自制音频 / 扩展计时 ----
    [HarmonyPatch(typeof(IngameScene), "GetCurrentTime")]
    public static class PatchIngameGetCurrentTime
    {
        private static void Postfix(ref float __result)
        {
            try { if (!AudioOverride.HasExtendedClock) return; float t = AudioOverride.StageTimeSec; if (t >= 0f) __result = t; } catch { }
        }
    }
    [HarmonyPatch(typeof(IngameScene), "_AdjustTimeWithAudioTime")]
    public static class PatchIngameAdjustTime
    {
        private static void Postfix(IngameScene __instance)
        {
            try
            {
                if (!AudioOverride.HasExtendedClock || __instance == null || __instance.Pointer == IntPtr.Zero) return;
                float t = AudioOverride.StageTimeSec;
                if (t >= 0f) __instance.currentTime = t;
            }
            catch { }
        }
    }
    [HarmonyPatch(typeof(IngameScene), "LateUpdate")]
    public static class PatchIngameLateUpdate
    {
        private static void Postfix(IngameScene __instance)
        {
            try
            {
                if (!AudioOverride.HasExtendedClock || __instance == null || __instance.Pointer == IntPtr.Zero) return;
                float t = AudioOverride.StageTimeSec;
                if (t >= 0f) __instance.currentTime = t;
            }
            catch { }
        }
    }
    [HarmonyPatch(typeof(IngameScene), "IngamePause")]
    public static class PatchIngamePause
    {
        private static void Postfix() { try { AudioOverride.PauseChan(); } catch { } }
    }
    [HarmonyPatch(typeof(IngameScene), "IngameResume")]
    public static class PatchIngameResume
    {
        private static void Postfix() { try { AudioOverride.ResumeChan(); } catch { } }
    }

    /// <summary>自定义音频覆盖 v2：FMOD Core 原生 createSound(path) 播放本地 wav，静音官方 BGM 并与舞台时钟（FMOD timeline ms）对齐。</summary>
    public static class AudioOverride
    {
        static StageSoundController ssc;
        static string loadedPath = "";
        static bool ready;
        static bool failed;
        static FMOD.Sound sound;
        static FMOD.Channel chan;
        static bool hasChan;
        static int lastTl = -1;
        static int sameTlTicks;
        static int lastLogTick;
        static int seekCount;
        static int nextSeekFrame = -1;
        static bool pausedByUs;
        // 自制曲走 FMOD Core 直通主通道，不受游戏 BGM 设置控制；音乐保持接近原曲响度（0.86），同时把游戏的击打/音效通道拉到最大，
        // 避免音乐盖住打击音效，也不能压得太小导致听不到音乐（用户两次反馈后的平衡值）。
        const float CUSTOM_BGM_VOLUME = 0.86f;
        static bool hitVolBoosted;
        static void BoostHitVolumes(StageSoundController sc)
        {
            if (hitVolBoosted) return;
            try
            {
                var smo = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<SoundManager>());
                if (smo == null || smo.Pointer == IntPtr.Zero) return;
                var sm = smo.TryCast<SoundManager>();
                if (sm == null) return;
                float oldHit = -1f, oldSfx = -1f;
                try { var cfg = UserConfigManager.Instance.GetConfig(); if (cfg != null) { oldHit = cfg.hitSoundVolume; oldSfx = cfg.SfxSoundVolume; } } catch { }
                try { sm.SetHitVolume(1f); } catch (Exception e1) { Log("SetHitVolume err " + e1.Message); }
                try { sm.SetSFXMasterVolume(1f); } catch (Exception e2) { Log("SetSFXMasterVolume err " + e2.Message); }
                hitVolBoosted = true;
                Log("hit volume boosted: cfgHit=" + oldHit + " cfgSfx=" + oldSfx + " -> 1.0");
            }
            catch (Exception e) { Log("BoostHitVolumes err " + e.Message); }
        }
        // ---- 长曲扩展时钟：借用的官方 FMOD 事件（如 Lucky Coaster ~128s）比自制曲短时会正常播完并归零，
        // 此后游戏原版时间轴会停/回到 0；从这里起改由自制音频自己的播放位置（播完后用帧时间续推）当舞台主时钟。 ----
        static bool extended;
        static int extClockMs;
        static int extLastFrame = -1;
        static int soundLenMs;
        static int extLastLogFrame;
        public static bool HasExtendedClock { get { return extended; } }
        public static void ResetStageClock()
        {
            extended = false; extClockMs = 0; extLastFrame = -1; pausedByUs = false;
        }
        public static int ReadClockMs()
        {
            if (!extended) return -1;
            if (hasChan)
            {
                try
                {
                    bool playing = false;
                    FMOD.Channel.FMOD5_Channel_IsPlaying(chan.handle, out playing);
                    uint cms = 0;
                    FMOD.Channel.FMOD5_Channel_GetPosition(chan.handle, out cms, FMOD.TIMEUNIT.MS);
                    bool finished = (!playing && cms == 0) || (soundLenMs > 0 && (int)cms >= soundLenMs - 20);
                    if (!finished)
                    {
                        extClockMs = (int)cms;
                        extLastFrame = Time.frameCount;
                        return extClockMs;
                    }
                }
                catch { }
            }
            // 音频已播完：舞台时间仍要继续推进到 EndOfTrack 触发结算；暂停（timeScale=0 / 调用了 IngamePause）时不推进
            if (extLastFrame != Time.frameCount)
            {
                if (Time.timeScale > 0.0001f && !pausedByUs)
                {
                    float dt = Time.unscaledDeltaTime;
                    if (dt > 0f && dt < 0.25f) extClockMs += (int)(dt * 1000f);
                }
                extLastFrame = Time.frameCount;
            }
            return extClockMs;
        }
        public static float StageTimeSec { get { int ms = ReadClockMs(); return ms < 0 ? -1f : ms / 1000f; } }
        public static void PauseChan()
        {
            if (hasChan)
            {
                try { FMOD.Channel.FMOD5_Channel_SetPaused(chan.handle, true); pausedByUs = true; } catch { }
            }
        }
        public static void ResumeChan()
        {
            if (hasChan)
            {
                try { FMOD.Channel.FMOD5_Channel_SetPaused(chan.handle, false); pausedByUs = false; } catch { }
            }
        }

        static void Log(string s) { try { Plugin.L.LogInfo("[Audio] " + s); } catch { } }

        // ---- 选曲界面试听：用 FMOD Core 播自制曲自己的 audio（最多 20 秒，切换曲目/进舞台/播完自动停） ----
        static FMOD.Sound pvSound;
        static FMOD.Channel pvChan;
        static bool pvHasChan;
        static string pvPath = "";
        static int pvStartTick = -1;

        public static void PreviewStop()
        {
            if (pvHasChan)
            {
                try { FMOD.Channel.FMOD5_Channel_Stop(pvChan.handle); } catch { }
                pvHasChan = false;
            }
            if (pvSound.handle != IntPtr.Zero)
            {
                try { pvSound.release(); } catch { }
            }
            pvSound = default(FMOD.Sound);
            pvChan = default(FMOD.Channel);
            pvPath = "";
        }

        public static void PreviewStart(string path)
        {
            try
            {
                if (pvHasChan && pvPath == path) return; // 同一首正在试听
                PreviewStop();
                var sys = FMODUnity.RuntimeManager.CoreSystem;
                var res = sys.createSound(path, FMOD.MODE.DEFAULT, out pvSound);
                if (res != FMOD.RESULT.OK || pvSound.handle == IntPtr.Zero) { Log("preview createSound fail " + res); return; }
                FMOD.ChannelGroup grp = default(FMOD.ChannelGroup);
                var pr = sys.playSound(pvSound, grp, true, out pvChan);
                if (pr != FMOD.RESULT.OK || pvChan.handle == IntPtr.Zero) { Log("preview playSound fail " + pr); PreviewStop(); return; }
                try { FMOD.Channel.FMOD5_Channel_SetVolume(pvChan.handle, 0.75f); } catch { }
                try { FMOD.Channel.FMOD5_Channel_SetPaused(pvChan.handle, false); } catch { }
                pvHasChan = true; pvPath = path; pvStartTick = Environment.TickCount;
                Log("preview started: " + path);
            }
            catch (Exception e) { Log("preview start err " + e.GetType().Name + " " + e.Message); }
        }

        static void PreviewTick()
        {
            if (!pvHasChan) return;
            bool playing = false;
            try { FMOD.Channel.FMOD5_Channel_IsPlaying(pvChan.handle, out playing); } catch { }
            int elapsed = Environment.TickCount - pvStartTick;
            if (!playing || elapsed > 20000 || elapsed < 0)
            {
                Log("preview stop (elapsed=" + elapsed + "ms playing=" + playing + ")");
                PreviewStop();
            }
        }

        static void Unload()
        {
            if (hasChan)
            {
                try { FMOD.Channel.FMOD5_Channel_Stop(chan.handle); } catch { }
                hasChan = false;
            }
            if (ready && sound.handle != IntPtr.Zero)
            {
                try { sound.release(); } catch { }
            }
            ready = false;
            sound = default(FMOD.Sound);
            chan = default(FMOD.Channel);
            loadedPath = "";
            ResetStageClock();
        }

        static void EnsureSound(string path)
        {
            if (loadedPath == path) return;
            Unload();
            loadedPath = path; ready = false; failed = false; hasChan = false;
            lastTl = -1; sameTlTicks = 0; pausedByUs = false; seekCount = 0;
            try
            {
                if (!System.IO.File.Exists(path)) { Plugin.L.LogError("[Audio] file not found: " + path); failed = true; return; }
                var sys = FMODUnity.RuntimeManager.CoreSystem;
                Log("coresys handle=" + sys.handle);
                var res = sys.createSound(path, FMOD.MODE.DEFAULT, out sound);
                Log("createSound res=" + res + " sound.handle=" + sound.handle);
                if (res != FMOD.RESULT.OK || sound.handle == IntPtr.Zero) { failed = true; return; }
                try
                {
                    uint len = 0; var lr = sound.getLength(out len, FMOD.TIMEUNIT.MS);
                    soundLenMs = (int)len;
                    Log("sound lenMs=" + len + " lr=" + lr);
                }
                catch (Exception le) { Log("getLength err " + le.GetType().Name); }
                ready = true;
                Log("FMOD sound ready: " + path);
            }
            catch (Exception e) { Plugin.L.LogError("[Audio] ensure err " + e); failed = true; }
        }

        static bool StartChannel(int tlMs)
        {
            try
            {
                var sys = FMODUnity.RuntimeManager.CoreSystem;
                FMOD.ChannelGroup grp = default(FMOD.ChannelGroup); // 空 = 主通道组
                var pr = sys.playSound(sound, grp, true, out chan);
                Log("playSound res=" + pr + " chan.handle=" + chan.handle);
                if (pr != FMOD.RESULT.OK || chan.handle == IntPtr.Zero) return false;
                hasChan = true;
                if (tlMs > 0) FMOD.Channel.FMOD5_Channel_SetPosition(chan.handle, (uint)tlMs, FMOD.TIMEUNIT.MS);
                FMOD.Channel.FMOD5_Channel_SetVolume(chan.handle, CUSTOM_BGM_VOLUME);
                FMOD.Channel.FMOD5_Channel_SetPaused(chan.handle, false);
                Log("channel started at ms=" + tlMs);
                return true;
            }
            catch (Exception e) { Plugin.L.LogError("[Audio] start err " + e); return false; }
        }

public static void ResetForNewBGM()
        {
            try { Unload(); } catch { }
            ssc = null; ingameScene = null;
            hitVolBoosted = false;
            ResetStageClock();
        }
        static IngameScene ingameScene;
        public static IngameScene FindIngame()
        {
            try
            {
                if (ingameScene != null && ingameScene.Pointer != IntPtr.Zero) return ingameScene;
                ingameScene = null;
                var o = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<IngameScene>());
                if (o != null && o.Pointer != IntPtr.Zero) ingameScene = o.TryCast<IngameScene>();
            }
            catch { }
            return ingameScene;
        }

        public static void Tick()
        {
            try { PreviewTick(); } catch { }
            string path = "";
            string sk0 = "";
            try
            {
                sk0 = Plugin.CurrentStageKey;
                Plugin.SongDef sd;
                if (!string.IsNullOrEmpty(sk0) && Plugin.SongByKey.TryGetValue(sk0, out sd) && !string.IsNullOrEmpty(sd.audio)) path = sd.audio;
            }
            catch { }
            if (string.IsNullOrEmpty(path))
            {
                if (string.IsNullOrEmpty(sk0)) { try { path = Plugin.CfgAudio.Value; } catch { } }
            }
            if (string.IsNullOrEmpty(path))
            {
                if (hasChan) Unload();
                return;
            }
            if (ssc == null || ssc.Pointer == IntPtr.Zero)
            {
                ssc = null;
                var so = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<StageSoundController>());
                if (so != null && so.Pointer != IntPtr.Zero) ssc = so.TryCast<StageSoundController>();
                if (ssc == null)
                {
                    if (hasChan) { Log("stage gone -> unload custom audio"); Unload(); }
                    extended = false;
                    return;
                }
            }
            EnsureSound(path);
            if (!ready && !failed) return;
            if (failed) return; // 创建失败：不静音官方
            BoostHitVolumes(ssc);

            // ---- 扩展时钟模式：借用的官方事件已经播完，舞台主时钟改由自制音频/扩展计时驱动 ----
            if (extended)
            {
                try { ssc.currentBgm.setVolume(0f); } catch { }
                bool tsPaused = Time.timeScale <= 0.0001f;
                if (tsPaused && !pausedByUs && hasChan) PauseChan();
                else if (!tsPaused && pausedByUs) ResumeChan();
                int clk = ReadClockMs();
                try { var igg = FindIngame(); if (igg != null && clk >= 0) igg.currentTime = clk / 1000f; } catch { }
                int fr = Time.frameCount;
                if (fr - extLastLogFrame >= 300)
                {
                    extLastLogFrame = fr;
                    int ptl = -1; try { ssc.currentBgm.getTimelinePosition(out ptl); } catch { }
                    float igt = -1f; try { var igg2 = FindIngame(); if (igg2 != null) igt = igg2.currentTime; } catch { }
                    bool playing0 = false; try { FMOD.Channel.FMOD5_Channel_IsPlaying(chan.handle, out playing0); } catch { }
                    Log("ext sync clock=" + clk + " chanPlaying=" + playing0 + " igt=" + igt + " proxyTl=" + ptl + " pausedByUs=" + pausedByUs + " ts=" + Time.timeScale);
                }
                return;
            }

            int tl = -1;
            try { ssc.currentBgm.getTimelinePosition(out tl); } catch { return; }
            if (tl < 0) return;
            // 静音官方 FMOD 事件
            try { ssc.currentBgm.setVolume(0f); } catch { }

            if (!hasChan)
            {
                StartChannel(tl);
                lastTl = tl; sameTlTicks = 0; nextSeekFrame = -1;
                return;
            }
            // 借用的官方事件播完：时间轴从 >5s 突然归零 → 切扩展时钟，不再把自制音频拉回 0 / 暂停
            if (lastTl > 5000 && tl < 1500)
            {
                extended = true;
                extLastLogFrame = 0;
                if (pausedByUs) ResumeChan();
                extClockMs = 0;
                try { uint c0 = 0; FMOD.Channel.FMOD5_Channel_GetPosition(chan.handle, out c0, FMOD.TIMEUNIT.MS); extClockMs = (int)c0; } catch { }
                extLastFrame = Time.frameCount;
                Log("proxy BGM ended (lastTl=" + lastTl + " tl=" + tl + " chan=" + extClockMs + ") -> extended clock");
                try { var igg3 = FindIngame(); if (igg3 != null) igg3.currentTime = extClockMs / 1000f; } catch { }
                return;
            }
            // 舞台时钟停住（暂停菜单）→ 暂停自定义通道
            if (tl == lastTl) sameTlTicks++; else { sameTlTicks = 0; lastTl = tl; }
            if (sameTlTicks >= 6)
            {
                if (!pausedByUs) { FMOD.Channel.FMOD5_Channel_SetPaused(chan.handle, true); pausedByUs = true; Log("paused at tl=" + tl); }
                return;
            }
            if (pausedByUs) { FMOD.Channel.FMOD5_Channel_SetPaused(chan.handle, false); pausedByUs = false; Log("resumed at tl=" + tl); nextSeekFrame = -1; }

            bool playing = false;
            try { FMOD.Channel.FMOD5_Channel_IsPlaying(chan.handle, out playing); } catch { }
            if (!playing && tl > 0)
            {
                Log("channel not playing (ended?) tl=" + tl + " -> respawn");
                hasChan = false;
                return;
            }
            uint cms = 0;
            try { FMOD.Channel.FMOD5_Channel_GetPosition(chan.handle, out cms, FMOD.TIMEUNIT.MS); } catch { }
            int drift = (int)cms - tl;
            int frame = Time.frameCount;
            if ((drift > 50 || drift < -50) && (nextSeekFrame < 0 || frame >= nextSeekFrame))
            {
                try { FMOD.Channel.FMOD5_Channel_SetPosition(chan.handle, (uint)tl, FMOD.TIMEUNIT.MS); } catch { }
                nextSeekFrame = frame + 90; // 冷却约 90 帧，避免连续拉回造成抖动
                seekCount++;
                if (seekCount < 20 || seekCount % 100 == 0) Log("seek to " + tl + " ms (was " + cms + ", drift=" + drift + ") n=" + seekCount);
            }
            if (frame - lastLogTick >= 300)
            {
                lastLogTick = frame;
                float vol = -1f, aud = -1f; bool mute = false;
                try { FMOD.Channel.FMOD5_Channel_GetVolume(chan.handle, out vol); FMOD.Channel.FMOD5_Channel_GetAudibility(chan.handle, out aud); FMOD.Channel.FMOD5_Channel_GetMute(chan.handle, out mute); } catch { }
                Log("sync tl=" + tl + " chan=" + cms + " drift=" + drift + " playing=" + playing + " vol=" + vol + " aud=" + aud + " mute=" + mute);
            }
        }
    }

    /// <summary>自制背景配套地形：把主题 SpriteShape 资产的贴图重绘成「海底珊瑚 + 沙地」并替换场景里的 SpriteShapeController。</summary>
    public static class StageTerrain
    {
        static void L(string s) { try { Plugin.L.LogInfo("[StageTerrain] " + s); } catch { } }
        const string OrigAssetName = "SpriteShape-ForestNew";

        static UnityEngine.U2D.SpriteShape customSs;
        static string customKey;
        static readonly List<UnityEngine.U2D.SpriteShapeController> swappedCtl = new List<UnityEngine.U2D.SpriteShapeController>();
        static readonly List<UnityEngine.U2D.SpriteShape> swappedOrig = new List<UnityEngine.U2D.SpriteShape>();
        static readonly HashSet<int> swappedIds = new HashSet<int>();
        static int lastScanFrame = -100;
        static bool buildFailed;

        static bool Alive(UnityEngine.Object o) { try { return o != null; } catch { return false; } }

        public static void RestoreAll()
        {
            int n = 0;
            try
            {
                for (int i = 0; i < swappedCtl.Count; i++)
                {
                    try
                    {
                        var c = swappedCtl[i];
                        if (Alive(c))
                        {
                            c.spriteShape = swappedOrig[i];
                            try { c.RefreshSpriteShape(); } catch { }
                            n++;
                        }
                    }
                    catch { }
                }
            }
            catch { }
            swappedCtl.Clear(); swappedOrig.Clear(); swappedIds.Clear();
            if (customSs != null && Alive(customSs)) { try { UnityEngine.Object.Destroy(customSs); } catch { } }
            _sideOverrides.Clear();
            _tileMode = false;
            customSs = null; customKey = null; buildFailed = false; lastScanFrame = -100; _bgDir = null;
            if (n > 0) L("restored controllers=" + n);
        }

        // ── 颜色变换（在 sRGB 数值上做 HSV 重映射）──
        static Color HsvToRgb(float h, float s, float v)
        {
            float hh = Mathf.Repeat(h, 1f) * 6f;
            int ii = (int)hh;
            float f = hh - ii;
            float p = v * (1f - s), q = v * (1f - s * f), t = v * (1f - s * (1f - f));
            switch (ii % 6)
            {
                case 0: return new Color(v, t, p, 1f);
                case 1: return new Color(q, v, p, 1f);
                case 2: return new Color(p, v, t, 1f);
                case 3: return new Color(p, q, v, 1f);
                case 4: return new Color(t, p, v, 1f);
                default: return new Color(v, p, q, 1f);
            }
        }

        /// <summary>绿色草丛 → 珊瑚粉红（草尖亮粉，根部深玫红）。</summary>
        static Color RecolorCoral(Color c)
        {
            float mx = Mathf.Max(c.r, Mathf.Max(c.g, c.b));
            float mn = Mathf.Min(c.r, Mathf.Min(c.g, c.b));
            if (mx <= 0.0001f) return c;
            float d = mx - mn;
            float s = d / mx;
            float h = 0f;
            if (d > 0.0001f)
            {
                if (mx == c.r) h = (c.g - c.b) / d;
                else if (mx == c.g) h = 2f + (c.b - c.r) / d;
                else h = 4f + (c.r - c.g) / d;
                h = h * 60f; if (h < 0f) h += 360f; h /= 360f;
            }
            float t = Mathf.Clamp01((h - 0.18f) / 0.28f);
            float nh = 0.925f + t * 0.11f; if (nh >= 1f) nh -= 1f;
            float ns = Mathf.Clamp01(s * 0.78f);
            float nv = mx > 0.5f ? Mathf.Clamp01(mx * 1.10f) : Mathf.Clamp01(mx * 0.96f);
            var o = HsvToRgb(nh, ns, nv);
            o.a = c.a;
            return o;
        }

        /// <summary>深棕泥土 → 暖色细沙（保留原贴图明暗纹理，提亮）。</summary>
        static Color RecolorSand(Color c)
        {
            float lum = 0.299f * c.r + 0.587f * c.g + 0.114f * c.b;
            float n = Mathf.Clamp01((lum - 0.065f) / 0.14f);
            return new Color(0.57f + (0.90f - 0.57f) * n, 0.48f + (0.82f - 0.48f) * n, 0.35f + (0.67f - 0.35f) * n, c.a);
        }

        static bool IsTopSprite(string name)
        {
            if (string.IsNullOrEmpty(name)) return false;
            string l = name.ToLowerInvariant();
            return l == "top" || l.EndsWith("top") || l.EndsWith("topleft") || l.EndsWith("topright");
        }

        static readonly Dictionary<string, Sprite> _sideOverrides = new Dictionary<string, Sprite>();
        static bool _tileMode = false;
        static string SideKeyOf(string name)
        {
            if (string.IsNullOrEmpty(name)) return null;
            if (name.EndsWith("BottomLeft")) return "bottomleft";
            if (name.EndsWith("BottomRight")) return "bottomright";
            if (name.EndsWith("Bottom")) return "bottom";
            if (name.EndsWith("Left")) return "left";
            if (name.EndsWith("Right")) return "right";
            return null;
        }

        static Texture2D MakeReadable(Texture2D src)
        {
            var rt = RenderTexture.GetTemporary(src.width, src.height, 0, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB);
            Graphics.Blit(src, rt);
            var prev = RenderTexture.active;
            RenderTexture.active = rt;
            var cp = new Texture2D(src.width, src.height, TextureFormat.RGBA32, false);
            cp.ReadPixels(new Rect(0, 0, src.width, src.height), 0, 0);
            cp.Apply(false, false);
            RenderTexture.active = prev;
            RenderTexture.ReleaseTemporary(rt);
            return cp;
        }

        static Sprite ConvertSprite(Sprite src, Dictionary<int, Texture2D> readableCache, Dictionary<string, Sprite> spriteCache)
        {
            if (src == null || !Alive(src)) return src;
            bool topStyle = IsTopSprite(src.name);
            string key = src.name + (topStyle ? "|T" : "|S");
            Sprite cached;
            if (spriteCache.TryGetValue(key, out cached) && Alive(cached)) return cached;
            // 使用完整官方/自定义 tileset 时不再做运行时换色，未覆盖的少数边角直接保留原贴图
            if (_tileMode) return src;
            if (!topStyle)
            {
                string sideKey = SideKeyOf(src.name);
                Sprite sideSp;
                if (sideKey != null && _sideOverrides.TryGetValue(sideKey, out sideSp) && Alive(sideSp))
                {
                    spriteCache[key] = sideSp;
                    return sideSp;
                }
            }
            var tex = src.texture;
            if (tex == null || !Alive(tex)) return src;
            int tid = tex.GetInstanceID();
            Texture2D rcTex;
            if (!readableCache.TryGetValue(tid, out rcTex) || !Alive(rcTex))
            {
                rcTex = MakeReadable(tex);
                readableCache[tid] = rcTex;
            }
            Rect tr = src.textureRect;
            int x = Mathf.RoundToInt(tr.x), y = Mathf.RoundToInt(tr.y), w = Mathf.RoundToInt(tr.width), h = Mathf.RoundToInt(tr.height);
            if (w <= 0 || h <= 0 || x < 0 || y < 0 || x + w > rcTex.width || y + h > rcTex.height) { L("bad textureRect " + src.name + " " + x + "," + y + "," + w + "," + h); return src; }
            Color[] origPx = rcTex.GetPixels(x, y, w, h);
            Color[] px = new Color[origPx.Length];
            for (int i = 0; i < px.Length; i++) px[i] = topStyle ? RecolorCoral(origPx[i]) : RecolorSand(origPx[i]);
            var nt = new Texture2D(w, h, TextureFormat.RGBA32, false);
            nt.name = "SW_" + src.name;
            nt.wrapMode = tex.wrapMode;
            nt.filterMode = tex.filterMode;
            nt.anisoLevel = tex.anisoLevel;
            nt.SetPixels(px, 0);
            nt.Apply(false, false);
            Vector2 pv = src.pivot;
            Vector2 pvN = new Vector2(pv.x / tr.width, pv.y / tr.height);
            if (pvN.x <= 0.0001f || pvN.y <= 0.0001f || pvN.x >= 0.9999f || pvN.y >= 0.9999f) pvN = new Vector2(0.5f, 0.5f);
            Sprite sp = Sprite.Create(nt, new Rect(0f, 0f, (float)w, (float)h), pvN, src.pixelsPerUnit, 0, SpriteMeshType.FullRect);
            sp.name = src.name;
            spriteCache[key] = sp;
            return sp;
        }

        static string _bgDir;
        public static void SetBgDir(string bgDir) { _bgDir = bgDir; }

        public static Texture2D LoadRawRgbaTexture(string path, string name)
        {
            try
            {
                if (string.IsNullOrEmpty(path) || !System.IO.File.Exists(path)) return null;
                byte[] raw = System.IO.File.ReadAllBytes(path);
                if (raw.Length < 8) { L("raw too small " + path); return null; }
                int w = BitConverter.ToInt32(raw, 0);
                int h = BitConverter.ToInt32(raw, 4);
                int need = w * h * 4;
                if (w <= 0 || h <= 0 || w > 4096 || h > 4096 || raw.Length - 8 < need) { L("raw header bad " + path + " " + w + "x" + h + " len=" + raw.Length); return null; }
                var t = new Texture2D(w, h, TextureFormat.RGBA32, false);
                var handle = System.Runtime.InteropServices.GCHandle.Alloc(raw, System.Runtime.InteropServices.GCHandleType.Pinned);
                try
                {
                    System.IntPtr p = new System.IntPtr(handle.AddrOfPinnedObject().ToInt64() + 8);
                    t.LoadRawTextureData(p, need);
                    t.Apply(false, false);
                }
                finally { handle.Free(); }
                t.name = name;
                return t;
            }
            catch (Exception e) { L("LoadRawRgbaTexture exc " + e.Message); return null; }
        }

        static Sprite MakeTilesetSprite(Texture2D t, string name)
        {
            t.wrapMode = TextureWrapMode.Clamp;
            t.filterMode = FilterMode.Bilinear;
            Sprite sp = Sprite.Create(t, new Rect(0f, 0f, (float)t.width, (float)t.height), new Vector2(0.5f, 0.5f), 128f, 0, SpriteMeshType.FullRect);
            sp.name = name;
            return sp;
        }

        static UnityEngine.U2D.SpriteShape BuildCustomAsset(UnityEngine.U2D.SpriteShape orig)
        {
            var clone = UnityEngine.Object.Instantiate(orig);
            _tileMode = false;
            if (clone == null) { L("Instantiate returned null"); return null; }
            var cs = clone.TryCast<UnityEngine.U2D.SpriteShape>();
            if (cs == null || cs.Pointer == IntPtr.Zero) { L("Instantiate cast failed"); return null; }
            cs.name = "SW_SpriteShape_Custom";
            var readableCache = new Dictionary<int, Texture2D>();
            var spriteCache = new Dictionary<string, Sprite>();
            // 可选：bgs/terrain/ 下的丰富地形 tileset（fill.png + top_*.png + topleft.png/topright.png），没有则退回运行时重绘
            string tileDir = !string.IsNullOrEmpty(_bgDir) ? System.IO.Path.Combine(_bgDir, "terrain") : null;
            bool hasTiles = tileDir != null && System.IO.Directory.Exists(tileDir);
            var topVariants = new List<Sprite>();
            Sprite cornerTL = null, cornerTR = null;
            Texture2D tileFill = null;
            if (hasTiles)
            {
                try
                {
                    tileFill = LoadRawRgbaTexture(System.IO.Path.Combine(tileDir, "fill.rgba"), "SW_terrain_fill");
                    if (tileFill != null) { tileFill.wrapMode = TextureWrapMode.Repeat; tileFill.filterMode = FilterMode.Bilinear; }
                    var files = System.IO.Directory.GetFiles(tileDir, "top_*.rgba");
                    Array.Sort(files, StringComparer.Ordinal);
                    for (int fi = 0; fi < files.Length; fi++)
                    {
                        string nm = System.IO.Path.GetFileNameWithoutExtension(files[fi]);
                        var tx = LoadRawRgbaTexture(files[fi], "SW_" + nm);
                        if (tx != null) topVariants.Add(MakeTilesetSprite(tx, nm));
                    }
                    var ttl = LoadRawRgbaTexture(System.IO.Path.Combine(tileDir, "topleft.rgba"), "SW_topleft");
                    if (ttl != null) cornerTL = MakeTilesetSprite(ttl, "topleft");
                    var ttr = LoadRawRgbaTexture(System.IO.Path.Combine(tileDir, "topright.rgba"), "SW_topright");
                    if (ttr != null) cornerTR = MakeTilesetSprite(ttr, "topright");
                    _sideOverrides.Clear();
                    string[] sideKeys = { "topleft", "topright", "bottom", "bottomleft", "bottomright", "left", "right" };
                    for (int sk = 0; sk < sideKeys.Length; sk++)
                    {
                        var stx = LoadRawRgbaTexture(System.IO.Path.Combine(tileDir, sideKeys[sk] + ".rgba"), "SW_" + sideKeys[sk]);
                        if (stx != null) _sideOverrides[sideKeys[sk]] = MakeTilesetSprite(stx, sideKeys[sk]);
                    }
                    L("tileset dir=" + tileDir + " fill=" + (tileFill != null ? tileFill.width + "x" + tileFill.height : "null") + " tops=" + topVariants.Count + " cornerTL=" + (cornerTL != null) + " cornerTR=" + (cornerTR != null) + " sides=" + _sideOverrides.Count);
                }
                catch (Exception te) { L("tileset load exc " + te.Message); }
            }
            _tileMode = tileFill != null && topVariants.Count > 0;
            // fillTexture：优先 tileset 的沙地填充；否则把原填充贴图重绘成沙地
            var ftex = orig.fillTexture;
            if (tileFill != null)
            {
                cs.fillTexture = tileFill;
            }
            else if (ftex != null && Alive(ftex))
            {
                var rc = MakeReadable(ftex);
                Color[] px = rc.GetPixels();
                for (int i = 0; i < px.Length; i++) px[i] = RecolorSand(px[i]);
                var nt = new Texture2D(rc.width, rc.height, TextureFormat.RGBA32, false);
                nt.name = "SW_" + ftex.name;
                nt.wrapMode = ftex.wrapMode;
                nt.filterMode = ftex.filterMode;
                nt.anisoLevel = ftex.anisoLevel;
                nt.SetPixels(px, 0);
                nt.Apply(false, false);
                cs.fillTexture = nt;
                UnityEngine.Object.Destroy(rc);
            }
            else L("orig fillTexture null");
            // angleRanges：重建列表，避免改到共享原资产；草沿(Top)换成 tileset 的多种变体
            var newArs = new Il2CppSystem.Collections.Generic.List<UnityEngine.U2D.AngleRange>();
            var origArs = orig.angleRanges;
            for (int ai = 0; origArs != null && ai < origArs.Count; ai++)
            {
                var ar0 = origArs[ai];
                var ar = new UnityEngine.U2D.AngleRange();
                ar.start = ar0.start; ar.end = ar0.end; ar.order = ar0.order;
                var nl = new Il2CppSystem.Collections.Generic.List<Sprite>();
                float amid = (ar.start + ar.end) * 0.5f;
                bool topRange = Mathf.Abs(amid) <= 46.5f;
                if (_tileMode && topRange && topVariants.Count > 0)
                {
                    for (int vi = 0; vi < topVariants.Count; vi++) nl.Add(topVariants[vi]);
                    ar.sprites = nl; newArs.Add(ar); continue;
                }
                if (_tileMode && !topRange)
                {
                    string sk = (amid > 46f && amid <= 135f) ? "right" : ((amid >= -135f && amid < -46f) ? "left" : ((Mathf.Abs(amid) > 135f) ? "bottom" : null));
                    Sprite sidePick;
                    if (sk != null && _sideOverrides.TryGetValue(sk, out sidePick) && sidePick != null)
                    {
                        nl.Add(sidePick);
                        ar.sprites = nl; newArs.Add(ar); continue;
                    }
                }
                if (ar0.sprites != null) for (int si = 0; si < ar0.sprites.Count; si++)
                {
                    var sp0 = ar0.sprites[si];
                    if (topVariants.Count > 0 && sp0 != null && Alive(sp0) && IsTopSprite(sp0.name))
                    {
                        for (int vi = 0; vi < topVariants.Count; vi++) nl.Add(topVariants[vi]);
                    }
                    else nl.Add(ConvertSprite(sp0, readableCache, spriteCache));
                }
                ar.sprites = nl;
                newArs.Add(ar);
            }
            cs.angleRanges = newArs;
            // cornerSprites：同样重建（避免改到共享原资产）；两端角块优先用 tileset
            var newCss = new Il2CppSystem.Collections.Generic.List<UnityEngine.U2D.CornerSprite>();
            var origCss = orig.cornerSprites;
            for (int ci = 0; origCss != null && ci < origCss.Count; ci++)
            {
                var c0 = origCss[ci];
                if (c0 == null) continue;
                var c1 = new UnityEngine.U2D.CornerSprite();
                c1.cornerType = c0.cornerType;
                string ct = "";
                try { ct = c0.cornerType.ToString(); } catch { }
                var nl = new Il2CppSystem.Collections.Generic.List<Sprite>();
                Sprite cSp = null;
                if (ct == "OuterTopLeft" && cornerTL != null) nl.Add(cornerTL);
                else if (ct == "OuterTopRight" && cornerTR != null) nl.Add(cornerTR);
                else if (_tileMode && ct == "OuterBottomLeft" && _sideOverrides.TryGetValue("bottomleft", out cSp) && cSp != null) nl.Add(cSp);
                else if (_tileMode && ct == "OuterBottomRight" && _sideOverrides.TryGetValue("bottomright", out cSp) && cSp != null) nl.Add(cSp);
                else if (_tileMode && ct == "OuterTopLeft" && _sideOverrides.TryGetValue("topleft", out cSp) && cSp != null) nl.Add(cSp);
                else if (_tileMode && ct == "OuterTopRight" && _sideOverrides.TryGetValue("topright", out cSp) && cSp != null) nl.Add(cSp);
                else if (c0.sprites != null) for (int si = 0; si < c0.sprites.Count; si++)
                {
                    nl.Add(ConvertSprite(c0.sprites[si], readableCache, spriteCache));
                }
                c1.sprites = nl;
                newCss.Add(c1);
            }
            cs.cornerSprites = newCss;
            L("custom terrain asset BUILT name=" + cs.name + " fill=" + (cs.fillTexture != null ? cs.fillTexture.name + " " + cs.fillTexture.width + "x" + cs.fillTexture.height + " wrap=" + cs.fillTexture.wrapMode : "null") + " angles=" + newArs.Count + " corners=" + newCss.Count + " topVariants=" + topVariants.Count + " sprites=" + spriteCache.Count + " readableTex=" + readableCache.Count);
            foreach (var kv in readableCache) { try { if (Alive(kv.Value)) UnityEngine.Object.Destroy(kv.Value); } catch { } }
            return cs;
        }

        static void ScanAndSwap(UnityEngine.U2D.SpriteShape orig)
        {
            int swapped = 0, total = 0;
            try
            {
                var all = UnityEngine.Object.FindObjectsOfType(Il2CppInterop.Runtime.Il2CppType.Of<UnityEngine.U2D.SpriteShapeController>(), true);
                if (all == null) return;
                for (int i = 0; i < all.Length; i++)
                {
                    var ssc = all[i].TryCast<UnityEngine.U2D.SpriteShapeController>();
                    if (ssc == null || ssc.Pointer == IntPtr.Zero) continue;
                    total++;
                    try
                    {
                        if (!ssc.gameObject.activeInHierarchy) continue;
                        int id = ssc.GetInstanceID();
                        if (swappedIds.Contains(id)) continue;
                        var cur = ssc.spriteShape;
                        if (cur == null || cur.Pointer == IntPtr.Zero) continue;
                        if (cur.name != OrigAssetName && cur != orig) continue;
                        swappedCtl.Add(ssc); swappedOrig.Add(cur); swappedIds.Add(id);
                        ssc.spriteShape = customSs;
                        if (swapped == 0) { try { L("ctl " + ssc.name + " fillPixelsPerUnit=" + ssc.fillPixelsPerUnit); } catch (Exception fe) { L("ctl props exc " + fe.Message); } }
                        try { ssc.RefreshSpriteShape(); } catch (Exception re) { L("refresh exc " + re.Message); }
                        swapped++;
                    }
                    catch (Exception e1) { L("swap ctl exc " + e1.Message); }
                }
            }
            catch (Exception e) { L("scan exc " + e.Message); }
            if (swapped > 0) L("swapped controllers=" + swapped + " total=" + total + " nowSwapped=" + swappedCtl.Count);
        }

        /// <summary>每帧调用（自制背景生效时）：首次构建重绘资产，之后低频扫描并替换地形控制器（含后生成的片段）。</summary>
        public static void Tick(StageDecoController ctl, string songKey)
        {
            try
            {
                if (buildFailed) return;
                if (customSs == null || !Alive(customSs))
                {
                    if (ctl == null || !Alive(ctl)) return;
                    UnityEngine.U2D.SpriteShape orig = null;
                    try
                    {
                        var ts = ctl.activeThemeSegment;
                        if (ts != null && ts.Pointer != IntPtr.Zero)
                        {
                            var th = ts.ThemeInstance;
                            if (th != null && th.Pointer != IntPtr.Zero)
                            {
                                var fs = th.spriteShape;
                                if (fs != null && fs.Pointer != IntPtr.Zero) orig = fs.spriteShape;
                            }
                        }
                    }
                    catch { }
                    if (orig == null || orig.Pointer == IntPtr.Zero) { buildFailed = true; L("orig terrain asset unavailable (theme.spriteShape.spriteShape null)"); return; }
                    if (orig.name != OrigAssetName) L("orig asset name differs: " + orig.name + " (will still use it)");
                    try { customSs = BuildCustomAsset(orig); } catch (Exception be) { L("build exc " + be.GetType().Name + " " + be.Message + " ST=" + be.StackTrace); customSs = null; }
                    if (customSs == null) { buildFailed = true; return; }
                    customKey = songKey;
                    lastScanFrame = -100;
                }
                if (Time.frameCount - lastScanFrame < 30) return;
                lastScanFrame = Time.frameCount;
                UnityEngine.U2D.SpriteShape origCur = null;
                try { var ts2 = ctl.activeThemeSegment; if (ts2 != null && ts2.Pointer != IntPtr.Zero) { var th2 = ts2.ThemeInstance; if (th2 != null && th2.Pointer != IntPtr.Zero) origCur = th2.spriteShape.spriteShape; } } catch { }
                ScanAndSwap(origCur);
            }
            catch (Exception e) { L("tick exc " + e.GetType().Name + " " + e.Message); }
        }
    }

    /// <summary>自制海底花海背景配套的动态场景特效（2026-12-26）：
    /// 挂在自制背景 Sprite(customGo) 下、SpriteBackground 层更高 order（背景之上、地形/角色之下），随镜头根节点移动。
    /// 贴图来自 bgs\fx\*.rgba（make_fx.py 生成）：上升气泡/泡沫、摇曳海草（绿海带 + 粉紫海草）、漂浮光斑/星芒/花瓣、斜射光柱。
    /// 切歌/离开舞台由 StageBg.CleanupCustom → StageFx.Cleanup 销毁；官方曲/无背景曲不创建。</summary>
    public static class StageFx
    {
        static void L(string s) { try { Plugin.L.LogInfo("[StageFx] " + s); } catch { } }
        static bool Alive(UnityEngine.Object o) { try { return o != null; } catch { return false; } }

        class BubbleFx { public Transform tr; public SpriteRenderer sr; public float x, y0, speed, amp, freq, phase, alpha; }
        class GlowFx { public Transform tr; public SpriteRenderer sr; public float x, y0, vy, amp, freq, phase, alpha; public bool sparkle; }
        class SwayFx { public Transform tr; public SpriteRenderer sr; public float baseRot, a1, w1, p1, a2, w2, p2, x0, y0, scroll; }
        class PetalFx { public Transform tr; public SpriteRenderer sr; public float x0, y0, vx, vy, rot, rotV, amp, freq, phase; }
        class RayFx { public Transform tr; public SpriteRenderer sr; public float baseRot, alpha, freq, phase; }
        class JellyFx { public Transform tr; public SpriteRenderer sr; public float x, y0, vy, amp, freq, phase, pulseFreq, pulsePhase, baseScale, alpha, tilt; }
        class FishFx { public Transform tr; public SpriteRenderer sr; public float x0, y, dir, speed, wobAmp, wobFreq, phase, baseScale, alpha; }
        class ParadeFx { public Transform tr; public SpriteRenderer sr; public int idx; public float stripW, period, speed, scale, y; }

        static Transform _root;
        static Transform _bgTr;
        static float _bgBaseScale = 1f;
        static bool _inited;
        static float _t;
        // 通用 scene.json 场景：背景滚动速度/呼吸缩放（默认=旧版海底 0.65 持续滚动）
        static float _bgScrollSpeed = 0.65f;
        static bool _bgBreathing = true;
        static readonly List<BubbleFx> _bubbles = new List<BubbleFx>();
        static readonly List<GlowFx> _glows = new List<GlowFx>();
        static readonly List<SwayFx> _weeds = new List<SwayFx>();
        static readonly List<PetalFx> _petals = new List<PetalFx>();
        static readonly List<RayFx> _rays = new List<RayFx>();
        static readonly List<SwayFx> _hangs = new List<SwayFx>();
        static readonly List<SwayFx> _fgSway = new List<SwayFx>();
        static readonly List<Transform> _bgTiles = new List<Transform>();
        static float _bgPeriod = 19.2f;
        static readonly List<JellyFx> _jellies = new List<JellyFx>();
        static readonly List<FishFx> _fishes = new List<FishFx>();
        static readonly List<ParadeFx> _parade = new List<ParadeFx>();
        static Camera _cam;
        static float _camBaseFov = 60f, _camBaseOrtho = 5f;
        static int _camLogCount;
        static bool _camInitLogged;
        static bool _fgLayerFixed;
        static int _fgLayerTryFrame = -100;

        const float HalfW = 9.6f, HalfH = 5.4f;
        const float GroundY = -2.42f; // 海底沙地表面在背景局部坐标里的高度（1080p 截图中地面顶缘 ≈ 距底 305px → -5.4+3.05）

        static float Rf(System.Random r, float a, float b) { return a + (float)r.NextDouble() * (b - a); }
        static float Wrap(float v, float lo, float hi) { float span = hi - lo; return lo + Mathf.Repeat(v - lo, span); }

        public static void SetBgScroll(Transform container, Transform[] tiles, float period)
        {
            _bgTr = container;
            _bgPeriod = period > 1f ? period : 19.2f;
            _bgTiles.Clear();
            if (tiles != null) for (int i = 0; i < tiles.Length; i++) if (tiles[i] != null) _bgTiles.Add(tiles[i]);
        }

        static void EnsureCam()
        {
            try
            {
                if (_cam != null && _cam.Pointer != IntPtr.Zero && Alive(_cam.gameObject)) return;
                _cam = null;
                var cams = Camera.allCameras;
                if (cams != null)
                {
                    for (int i = 0; i < cams.Length; i++)
                    {
                        var c = cams[i];
                        if (c == null || c.Pointer == IntPtr.Zero) continue;
                        if (!c.enabled || !c.gameObject.activeInHierarchy) continue;
                        _cam = c; break;
                    }
                }
                if (_cam == null) { var mc = Camera.main; if (mc != null && mc.Pointer != IntPtr.Zero) _cam = mc; }
                if (_cam != null)
                {
                    _camBaseFov = _cam.fieldOfView > 1f ? _cam.fieldOfView : 60f;
                    _camBaseOrtho = _cam.orthographicSize > 0.1f ? _cam.orthographicSize : 5f;
                    if (!_camInitLogged)
                    {
                        _camInitLogged = true;
                        try
                        {
                            var pm = _cam.projectionMatrix;
                            L("CAMZOOM init name=" + _cam.name + " ortho=" + _cam.orthographic + " fov=" + _camBaseFov.ToString("0.0") + " osize=" + _camBaseOrtho.ToString("0.00") + " pm00=" + pm.m00.ToString("0.000") + " pm11=" + pm.m11.ToString("0.000") + " pm22=" + pm.m22.ToString("0.000") + " pm23=" + pm.m23.ToString("0.000"));
                        }
                        catch { }
                    }
                }
            }
            catch { }
        }

        public static float CameraZoomFactor(float T)
        {
            float breathe = 0.5f + 0.5f * Mathf.Sin(T * 0.24f);
            float cyc = Mathf.Repeat(T, 9.5f) / 9.5f;
            float pulse = 0f;
            if (cyc < 0.24f) { float u = cyc / 0.24f; pulse = 0.5f - 0.5f * Mathf.Cos(u * 2f * Mathf.PI); }
            return 1f + 0.020f * breathe + 0.032f * pulse;
        }

        /// <summary>镜头呼吸缩放（在 LateUpdate 调用）：缓慢推拉 + 每 9.5 秒一次轻推近景，永不外扩避免露出背景边缘。</summary>
        public static void ApplyCameraZoom()
        {
            try
            {
                if (!_inited) return;
                EnsureCam();
                if (_cam == null || _cam.Pointer == IntPtr.Zero || !Alive(_cam.gameObject)) return;
                float z = CameraZoomFactor(_t);
                if (_cam.orthographic)
                {
                    if (_camBaseOrtho > 0.1f) _cam.orthographicSize = _camBaseOrtho / z;
                }
                else
                {
                    float half = Mathf.Tan(_camBaseFov * 0.5f * Mathf.Deg2Rad) / z;
                    _cam.fieldOfView = Mathf.Clamp(2f * Mathf.Atan(half) * Mathf.Rad2Deg, 8f, 120f);
                }
                if (_camLogCount < 5 && _t >= _camLogCount + 1f)
                {
                    _camLogCount++;
                    try
                    {
                        var pm = _cam.projectionMatrix;
                        L("CAMZOOM t=" + _t.ToString("0.0") + " z=" + z.ToString("0.000") + " ortho=" + _cam.orthographic + " fov=" + _cam.fieldOfView.ToString("0.00") + " osize=" + _cam.orthographicSize.ToString("0.000") + " pm11=" + pm.m11.ToString("0.000") + " pm23=" + pm.m23.ToString("0.000"));
                    }
                    catch { }
                }
            }
            catch { }
        }

        /// <summary>前景剪影建好时地形可能还没生成 → 之后每 20 帧找一次地形的排序层，找到后把前景珊瑚/海草挂到地形层之上。</summary>
        public static void TryFixFgLayer()
        {
            if (_fgLayerFixed || _fgSway.Count == 0) return;
            if (Time.frameCount - _fgLayerTryFrame < 20) return;
            _fgLayerTryFrame = Time.frameCount;
            int fl = 0;
            try
            {
                var allR = UnityEngine.Object.FindObjectsOfType(Il2CppInterop.Runtime.Il2CppType.Of<UnityEngine.U2D.SpriteShapeRenderer>(), true);
                if (allR != null)
                {
                    for (int i = 0; i < allR.Length; i++)
                    {
                        var r = allR[i].TryCast<UnityEngine.U2D.SpriteShapeRenderer>();
                        if (r == null || r.Pointer == IntPtr.Zero) continue;
                        int id = 0; string ln = "";
                        try { id = r.sortingLayerID; ln = r.sortingLayerName; } catch { }
                        if (id == 0) continue;
                        if ((!string.IsNullOrEmpty(ln) && ln.Contains("CharacterUnder")) || r.sortingOrder >= 30)
                        {
                            fl = id;
                            break;
                        }
                    }
                }
            }
            catch { }
            if (fl != 0)
            {
                for (int i = 0; i < _fgSway.Count; i++)
                {
                    try { if (_fgSway[i].sr != null && _fgSway[i].sr.Pointer != IntPtr.Zero) _fgSway[i].sr.sortingLayerID = fl; } catch { }
                }
                _fgLayerFixed = true;
                L("fg layer FIXED id=" + fl + " n=" + _fgSway.Count);
            }
        }

        public static void Cleanup()
        {
            try { if (_root != null && Alive(_root.gameObject)) UnityEngine.Object.Destroy(_root.gameObject); } catch { }
            _root = null; _bgTr = null; _inited = false;
            _bubbles.Clear(); _glows.Clear(); _weeds.Clear(); _petals.Clear(); _rays.Clear();
            _hangs.Clear(); _fgSway.Clear(); _jellies.Clear(); _fishes.Clear(); _parade.Clear(); _bgTiles.Clear(); _bgPeriod = 19.2f;
            _cam = null; _camInitLogged = false; _camLogCount = 0; _t = 0f;
            _bgScrollSpeed = 0.65f; _bgBreathing = true;
            _fgLayerFixed = false; _fgLayerTryFrame = -100;
        }

        static string FPath(Transform t)
        {
            try { string s = t.name; int d = 0; while (t.parent != null && d < 10) { t = t.parent; s = t.name + "/" + s; d++; } return s; } catch { return "?"; }
        }

        public static void LogCameras()
        {
            try
            {
                var cams = Camera.allCameras;
                L("CAMCOUNT=" + (cams == null ? -1 : cams.Length));
                for (int i = 0; cams != null && i < cams.Length; i++)
                {
                    var c = cams[i];
                    if (c == null || c.Pointer == IntPtr.Zero) continue;
                    try
                    {
                        Vector3 p = c.transform.position;
                        L("CAMX[" + i + "] name=" + c.name + " path=" + FPath(c.transform) + " ortho=" + c.orthographic + " size=" + c.orthographicSize.ToString("0.00") + " fov=" + c.fieldOfView.ToString("0.0") + " depth=" + c.depth.ToString("0.0") + " en=" + c.enabled + " act=" + c.gameObject.activeInHierarchy + " hasTgt=" + (c.targetTexture != null ? 1 : 0) + " pos=" + p.x.ToString("0.0") + "," + p.y.ToString("0.0") + "," + p.z.ToString("0.0"));
                    }
                    catch (Exception ce) { L("CAMX[" + i + "] err " + ce.Message); }
                }
            }
            catch (Exception e) { L("LogCameras exc " + e.Message); }
        }

        static Sprite MakeFxSprite(string dir, string name, Vector2 pivot)
        {
            try
            {
                string path = System.IO.Path.Combine(dir, name + ".rgba");
                var tex = StageTerrain.LoadRawRgbaTexture(path, "SW_fx_" + name);
                if (tex == null) return null;
                tex.wrapMode = TextureWrapMode.Clamp;
                tex.filterMode = FilterMode.Bilinear;
                var sp = Sprite.Create(tex, new Rect(0f, 0f, (float)tex.width, (float)tex.height), pivot, 100f, 0, SpriteMeshType.FullRect);
                sp.name = "SW_fx_" + name;
                return sp;
            }
            catch (Exception e) { L("sprite " + name + " exc " + e.Message); return null; }
        }

        static SpriteRenderer Child(string name, Sprite sprite, int layerId, int order, Color color, float x, float y, float sx, float sy, float rotZ)
        {
            var go = new GameObject(name);
            go.transform.SetParent(_root, false);
            go.transform.localPosition = new Vector3(x, y, 0f);
            go.transform.localRotation = Quaternion.Euler(0f, 0f, rotZ);
            go.transform.localScale = new Vector3(sx, sy, 1f);
            var sr = go.AddComponent<SpriteRenderer>();
            sr.sprite = sprite;
            sr.sortingLayerID = layerId;
            sr.sortingOrder = order;
            sr.color = color;
            return sr;
        }

        /// <summary>进入带自制背景的舞台时调用一次：生成全部动态特效对象（随机种子固定，重进舞台观感一致）。</summary>
        public static void Setup(Transform parent, string fxDir, int sortingLayerId, string scenePath = null)
        {
            try
            {
                if (!string.IsNullOrEmpty(scenePath) && System.IO.File.Exists(scenePath))
                {
                    if (SetupScene(parent, fxDir, sortingLayerId, scenePath)) return;
                    L("scene json failed, fallback legacy ocean scene: " + scenePath);
                }
                Cleanup();
                if (parent == null) return;
                if (string.IsNullOrEmpty(fxDir) || !System.IO.Directory.Exists(fxDir)) { L("fx dir missing: " + fxDir); return; }
                var spBubble = MakeFxSprite(fxDir, "bubble", new Vector2(0.5f, 0.5f));
                var spGlow = MakeFxSprite(fxDir, "glow", new Vector2(0.5f, 0.5f));
                var spSparkle = MakeFxSprite(fxDir, "sparkle", new Vector2(0.5f, 0.5f));
                var spPetal = MakeFxSprite(fxDir, "petal", new Vector2(0.5f, 0.5f));
                var spWeedA = MakeFxSprite(fxDir, "seaweed_a", new Vector2(0.5f, 0f));
                var spWeedB = MakeFxSprite(fxDir, "seaweed_b", new Vector2(0.5f, 0f));
                var spRay = MakeFxSprite(fxDir, "ray", new Vector2(0.5f, 0.5f));
                var spJelly = MakeFxSprite(fxDir, "jellyfish", new Vector2(0.5f, 0.5f));
                var spFish = MakeFxSprite(fxDir, "fish", new Vector2(0.5f, 0.5f));
                var spFgKelp = MakeFxSprite(fxDir, "fg_kelp", new Vector2(0.5f, 0f));
                if (spBubble == null && spWeedA == null && spRay == null) { L("no fx sprites loaded from " + fxDir); return; }
                var rootGo = new GameObject("SongWorkshopStageFx");
                _root = rootGo.transform;
                _root.SetParent(parent, false);
                _root.localPosition = Vector3.zero;
                _root.localRotation = Quaternion.identity;
                // 父节点按背景图比例可能有缩放（如 16:9 无缝循环背景 1680x945 → 1.143），把 _root 反向缩放回世界单位，
                // 保证所有特效仍按屏幕坐标系（HalfW=9.6）排布。
                float pxs = parent.localScale.x, pys = parent.localScale.y;
                _root.localScale = new Vector3((pxs > 0.01f ? 1f / pxs : 1f), (pys > 0.01f ? 1f / pys : 1f), 1f);
                _t = 0f;
                var rng = new System.Random(20261226);

                // 1) 斜射光柱（最底层 order 2~4，缓慢明暗呼吸 + 轻微摆动）
                if (spRay != null)
                {
                    float[] xs = { -7.0f, -3.3f, 0.6f, 4.6f };
                    float[] rots = { 10f, -8f, 9f, -11f };
                    for (int i = 0; i < xs.Length; i++)
                    {
                        float sx = Rf(rng, 1.25f, 2.15f), sy = 1.05f;
                        float y = 5.55f - 5.12f * sy;
                        float a = Rf(rng, 0.34f, 0.50f);
                        var col = new Color(0.84f, 0.96f, 1f, a);
                        var sr = Child("fx_ray" + i, spRay, sortingLayerId, 2 + (i & 1), col, xs[i], y, sx, sy, rots[i]);
                        _rays.Add(new RayFx { tr = sr.transform, sr = sr, baseRot = rots[i], alpha = a, freq = Rf(rng, 0.35f, 0.7f), phase = Rf(rng, 0f, 6.283f) });
                    }
                }

                // 2) 柔和光斑 / 四芒星（背景之上，缓慢上浮或原地闪烁）
                if (spGlow != null)
                {
                    Color[] palette = { new Color(0.72f, 0.94f, 1f), new Color(1f, 0.96f, 0.84f), new Color(1f, 0.80f, 0.90f) };
                    for (int i = 0; i < 18; i++)
                    {
                        float sc = Rf(rng, 0.10f, 0.34f);
                        var pc = palette[rng.Next(0, palette.Length)];
                        float a = Rf(rng, 0.26f, 0.52f);
                        var col = new Color(pc.r, pc.g, pc.b, a);
                        float x = Rf(rng, -9.2f, 9.2f), y = Rf(rng, -4.6f, 5.0f);
                        var sr = Child("fx_glow" + i, spGlow, sortingLayerId, 5 + rng.Next(0, 3), col, x, y, sc, sc, 0f);
                        _glows.Add(new GlowFx { tr = sr.transform, sr = sr, x = x, y0 = y, vy = Rf(rng, 0.045f, 0.16f), amp = Rf(rng, 0.10f, 0.4f), freq = Rf(rng, 0.5f, 1.4f), phase = Rf(rng, 0f, 6.283f), alpha = a, sparkle = false });
                    }
                }
                if (spSparkle != null)
                {
                    for (int i = 0; i < 16; i++)
                    {
                        float sc = Rf(rng, 0.10f, 0.28f);
                        float a = Rf(rng, 0.55f, 0.9f);
                        var col = new Color(0.96f, 0.99f, 1f, a);
                        float x = Rf(rng, -9.2f, 9.2f), y = Rf(rng, -2.0f, 4.9f);
                        var sr = Child("fx_spark" + i, spSparkle, sortingLayerId, 9 + rng.Next(0, 3), col, x, y, sc, sc, Rf(rng, 0f, 45f));
                        _glows.Add(new GlowFx { tr = sr.transform, sr = sr, x = x, y0 = y, vy = 0f, amp = 0f, freq = Rf(rng, 0.7f, 1.9f), phase = Rf(rng, 0f, 6.283f), alpha = a, sparkle = true });
                    }
                }

                // 3) 上升气泡 / 泡沫（从画面底部升到顶部，左右轻摆，首尾淡入淡出）
                if (spBubble != null)
                {
                    for (int i = 0; i < 30; i++)
                    {
                        float u = (float)rng.NextDouble();
                        float sc = 0.11f + (float)Math.Pow(u, 1.8) * 0.40f;   // 多数小泡 + 少量大泡
                        float x = Rf(rng, -9.25f, 9.25f);
                        float y0 = Rf(rng, -5.6f, 5.6f);
                        float speed = Rf(rng, 0.22f, 0.58f) * (0.75f + 0.55f * sc);
                        float alpha = Rf(rng, 0.32f, 0.66f);
                        var col = new Color(0.92f, 0.985f, 1f, alpha);
                        var sr = Child("fx_bubble" + i, spBubble, sortingLayerId, 11 + rng.Next(0, 5), col, x, y0, sc, sc, Rf(rng, -18f, 18f));
                        _bubbles.Add(new BubbleFx { tr = sr.transform, sr = sr, x = x, y0 = y0, speed = speed, amp = Rf(rng, 0.10f, 0.50f), freq = Rf(rng, 0.45f, 1.3f), phase = Rf(rng, 0f, 6.283f), alpha = alpha });
                    }
                }

                // 4) 花瓣（从右往左慢慢飘过，边飘边转）
                if (spPetal != null)
                {
                    for (int i = 0; i < 12; i++)
                    {
                        float sc = Rf(rng, 0.13f, 0.28f);
                        float a = Rf(rng, 0.55f, 0.85f);
                        var col = new Color(1f, 0.94f, 0.97f, a);
                        float x = Rf(rng, -9.5f, 9.5f), y = Rf(rng, -4.4f, 4.8f);
                        var sr = Child("fx_petal" + i, spPetal, sortingLayerId, 16 + rng.Next(0, 3), col, x, y, sc, sc, Rf(rng, 0f, 360f));
                        _petals.Add(new PetalFx { tr = sr.transform, sr = sr, x0 = x, y0 = y, vx = Rf(rng, -0.50f, -0.16f), vy = Rf(rng, -0.04f, 0.04f), rot = Rf(rng, 0f, 360f), rotV = Rf(rng, -28f, 28f), amp = Rf(rng, 0.15f, 0.5f), freq = Rf(rng, 0.35f, 0.85f), phase = Rf(rng, 0f, 6.283f) });
                    }
                }

                // 5) 海草（锚在画面下沿之外、从画面底部向上长；地面实心段被地形遮住下半截，缺口时从底部自然长出，不会半空漂浮）
                if (spWeedA != null || spWeedB != null)
                {
                    int nW = 16;
                    for (int i = 0; i < nW; i++)
                    {
                        bool pink = (i % 5 == 3) || (i % 7 == 5);
                        var sp = pink ? spWeedB : spWeedA;
                        if (sp == null) sp = pink ? spWeedA : spWeedB;
                        if (sp == null) continue;
                        float x = -9.15f + (i + 0.5f) * (18.3f / nW) + Rf(rng, -0.38f, 0.38f);
                        float y = -6.10f - Rf(rng, 0.02f, 0.28f);
                        float sc = Rf(rng, 0.82f, 1.12f) * (pink ? 0.80f : 1f);
                        float a = 0.94f;
                        var col = pink ? new Color(1f, 0.95f, 0.98f, a) : new Color(0.92f, 1f, 0.95f, a);
                        float baseRot = Rf(rng, -5f, 5f);
                        var sr = Child("fx_weed" + i, sp, sortingLayerId, 19 + rng.Next(0, 4), col, x, y, sc, sc, baseRot);
                        _weeds.Add(new SwayFx { tr = sr.transform, sr = sr, baseRot = baseRot, a1 = Rf(rng, 3.2f, 6.8f), w1 = Rf(rng, 0.75f, 1.30f), p1 = Rf(rng, 0f, 6.283f), a2 = Rf(rng, 1.4f, 3.0f), w2 = Rf(rng, 1.9f, 3.1f), p2 = Rf(rng, 0f, 6.283f), x0 = x, y0 = y, scroll = 0.80f });
                    }
                }

                // 6) 顶部垂挂海带帘（锚在画面上沿，叶尖向下，像官方吊灯/铁链一样随波摆动）
                if (spWeedA != null || spWeedB != null)
                {
                    int nH = 12;
                    for (int i = 0; i < nH; i++)
                    {
                        bool pink = (i % 4 == 1) || (i % 7 == 4);
                        var sp = pink ? spWeedB : spWeedA;
                        if (sp == null) sp = pink ? spWeedA : spWeedB;
                        if (sp == null) continue;
                        float x = -9.35f + (i + 0.5f) * (18.7f / nH) + Rf(rng, -0.42f, 0.42f);
                        float y = HalfH + 0.62f;   // 锚点上移，隐藏海草根部粗端，只垂下柔和的叶身
                        float lenSc = Rf(rng, 0.58f, 1.02f);
                        float widSc = Rf(rng, 0.34f, 0.60f) * (pink ? 0.86f : 1f);
                        float a = Rf(rng, 0.86f, 0.96f);
                        var col = pink ? new Color(1f, 0.92f, 0.98f, a) : new Color(0.90f, 1f, 0.94f, a);
                        float baseRot = Rf(rng, -4f, 4f);
                        var sr = Child("fx_hang" + i, sp, sortingLayerId, 23 + rng.Next(0, 3), col, x, y, widSc, -lenSc, baseRot);
                        _hangs.Add(new SwayFx { tr = sr.transform, sr = sr, baseRot = baseRot, a1 = Rf(rng, 4.2f, 8.8f), w1 = Rf(rng, 0.70f, 1.20f), p1 = Rf(rng, 0f, 6.283f), a2 = Rf(rng, 1.4f, 3.2f), w2 = Rf(rng, 1.5f, 2.5f), p2 = Rf(rng, 0f, 6.283f), x0 = x, y0 = y, scroll = 1.05f });
                    }
                }

                // 7) 发光水母（缓慢漂浮上升、伞盖节律脉动）
                if (spJelly != null)
                {
                    Color[] jc = { new Color(1f, 0.80f, 0.93f), new Color(0.87f, 0.80f, 1f), new Color(0.74f, 0.95f, 1f), new Color(1f, 0.86f, 0.82f) };
                    float[] jx = { -7.7f, -2.9f, 2.6f, 7.4f };
                    float[] jy = { 1.9f, 3.5f, 0.2f, 4.1f };
                    for (int i = 0; i < jx.Length; i++)
                    {
                        float sc = Rf(rng, 0.42f, 0.72f);
                        float a = Rf(rng, 0.72f, 0.90f);
                        var pc = jc[i % jc.Length];
                        var col = new Color(pc.r, pc.g, pc.b, a);
                        var sr = Child("fx_jelly" + i, spJelly, sortingLayerId, 8 + rng.Next(0, 3), col, jx[i], jy[i], sc, sc, 0f);
                        _jellies.Add(new JellyFx { tr = sr.transform, sr = sr, x = jx[i], y0 = jy[i], vy = Rf(rng, 0.035f, 0.085f), amp = Rf(rng, 0.28f, 0.62f), freq = Rf(rng, 0.22f, 0.48f), phase = Rf(rng, 0f, 6.283f), pulseFreq = Rf(rng, 1.3f, 2.1f), pulsePhase = Rf(rng, 0f, 6.283f), baseScale = sc, alpha = a, tilt = Rf(rng, -7f, 7f) });
                    }
                }

                // 8) 游鱼群（两群：一群自右向左穿过中上层，一群自左向右游过中层）
                if (spFish != null)
                {
                    float[] leaderY = { 2.85f, 0.85f };
                    float[] speeds = { 1.30f, 1.00f };
                    int[] counts = { 7, 6 };
                    float[] dirs = { -1f, 1f };
                    float[] startX = { 7.5f, -7.5f };
                    for (int g = 0; g < 2; g++)
                    {
                        for (int k = 0; k < counts[g]; k++)
                        {
                            float offX = -dirs[g] * k * 0.46f + Rf(rng, -0.06f, 0.06f);
                            float offY = ((k % 3) - 1) * 0.30f + (k == 0 ? 0.05f : 0f) + Rf(rng, -0.05f, 0.05f);
                            float sc = k == 0 ? Rf(rng, 0.24f, 0.30f) : Rf(rng, 0.15f, 0.22f);
                            float a = Rf(rng, 0.58f, 0.82f);
                            var col = new Color(0.80f, 0.95f, 1f, a);
                            var sr = Child("fx_fish" + g + "_" + k, spFish, sortingLayerId, 7 + rng.Next(0, 2), col, startX[g] + offX, leaderY[g] + offY, sc, sc, 0f);
                            sr.flipX = dirs[g] > 0f;
                            _fishes.Add(new FishFx { tr = sr.transform, sr = sr, x0 = startX[g] + offX, y = leaderY[g] + offY, dir = dirs[g], speed = speeds[g], wobAmp = Rf(rng, 0.08f, 0.18f), wobFreq = Rf(rng, 1.0f, 1.7f), phase = Rf(rng, 0f, 6.283f), baseScale = sc, alpha = a });
                        }
                    }
                }

                // 9) 前景底部剪影（暗色珊瑚/海草，位于沙地地形之前、角色与音符之下，形成前景纵深）
                int fgLayer = sortingLayerId;
                try
                {
                    int fl = UnityEngine.SortingLayer.NameToID("SpriteMapLayer1CharacterUnder");
                    if (fl != 0) fgLayer = fl;
                    if (fgLayer == sortingLayerId)
                    {
                        // NameToID 在本作里查不到（自定义 negative id），改用场景里地形的 SpriteShapeRenderer 实际 sortingLayerID
                        var ssArr = UnityEngine.Object.FindObjectsOfType(Il2CppInterop.Runtime.Il2CppType.Of<UnityEngine.U2D.SpriteShapeRenderer>(), true);
                        if (ssArr != null)
                        {
                            for (int si = 0; si < ssArr.Length; si++)
                            {
                                var ssr0 = ssArr[si].TryCast<UnityEngine.U2D.SpriteShapeRenderer>();
                                if (ssr0 == null || ssr0.Pointer == IntPtr.Zero) continue;
                                string ln0 = "";
                                try { ln0 = ssr0.sortingLayerName; } catch { }
                                if (!string.IsNullOrEmpty(ln0) && ln0.Contains("CharacterUnder"))
                                {
                                    fgLayer = ssr0.sortingLayerID;
                                    break;
                                }
                            }
                        }
                    }
                }
                catch { }
                // 9) 前景底部水彩海带（低透明度柔焦水彩贴图，锚在画面下沿外，只露上层叶片；实心地面/缺口都自然）
                if (spFgKelp != null)
                {
                    float[] fx = { -8.6f, -4.4f, -0.2f, 4.2f, 8.4f };
                    for (int i = 0; i < fx.Length; i++)
                    {
                        float sc = Rf(rng, 0.54f, 0.70f);
                        float a = Rf(rng, 0.50f, 0.66f);
                        float baseRot = Rf(rng, -4f, 4f);
                        float xF = fx[i] + Rf(rng, -0.45f, 0.45f);
                        float yF = -6.75f;
                        var col = new Color(0.76f, 0.90f, 0.98f, a);
                        var sr = Child("fx_fgkelp" + i, spFgKelp, fgLayer, 59 + rng.Next(0, 3), col, xF, yF, sc, sc, baseRot);
                        _fgSway.Add(new SwayFx { tr = sr.transform, sr = sr, baseRot = baseRot, a1 = Rf(rng, 2.0f, 4.2f), w1 = Rf(rng, 0.55f, 0.90f), p1 = Rf(rng, 0f, 6.283f), a2 = Rf(rng, 0.8f, 1.8f), w2 = Rf(rng, 1.1f, 1.9f), p2 = Rf(rng, 0f, 6.283f), x0 = xF, y0 = yF, scroll = 1.45f });
                    }
                }

                _inited = true;
                L("stage fx READY bubbles=" + _bubbles.Count + " glows=" + _glows.Count + " petals=" + _petals.Count + " weeds=" + _weeds.Count + " rays=" + _rays.Count + " hangs=" + _hangs.Count + " jellies=" + _jellies.Count + " fish=" + _fishes.Count + " fg=" + _fgSway.Count + " fgLayer=" + fgLayer + " layer=" + sortingLayerId + " dir=" + fxDir);
            }
            catch (Exception e) { L("setup exc " + e.GetType().Name + " " + e.Message); }
        }

        // ── 通用 scene.json 场景与粒子层 ────────────────────────────────────────────
        static float RfR(System.Random r, float a, float b) { return a + (float)r.NextDouble() * (b - a); }

        static Color ParseHexColor(string hex)
        {
            try
            {
                if (!string.IsNullOrEmpty(hex))
                {
                    string t = hex.Trim().TrimStart('#');
                    if (t.Length == 6)
                    {
                        int v = int.Parse(t, System.Globalization.NumberStyles.HexNumber, System.Globalization.CultureInfo.InvariantCulture);
                        return new Color(((v >> 16) & 255) / 255f, ((v >> 8) & 255) / 255f, (v & 255) / 255f, 1f);
                    }
                }
            }
            catch { }
            return Color.white;
        }

        static bool SetupScene(Transform parent, string fxDir, int sortingLayerId, string scenePath)
        {
            try
            {
                if (parent == null) return false;
                var obj = Plugin.ParseJsonFile(scenePath) as Dictionary<string, object>;
                if (obj == null) return false;
                object lv;
                if (!obj.TryGetValue("layers", out lv)) return false;
                var layers = lv as List<object>;
                if (layers == null) return false;
                if (string.IsNullOrEmpty(fxDir) || !System.IO.Directory.Exists(fxDir)) { L("scene fx dir missing: " + fxDir); return false; }
                Cleanup();
                _bgScrollSpeed = Plugin.DictFloat(obj, "bgScroll", 0f);
                _bgBreathing = Plugin.DictBool(obj, "bgBreathing", true);
                var rootGo = new GameObject("SongWorkshopStageFx");
                _root = rootGo.transform;
                _root.SetParent(parent, false);
                _root.localPosition = Vector3.zero;
                _root.localRotation = Quaternion.identity;
                float pxs = parent.localScale.x, pys = parent.localScale.y;
                _root.localScale = new Vector3(pxs > 0.01f ? 1f / pxs : 1f, pys > 0.01f ? 1f / pys : 1f, 1f);
                _t = 0f;
                var rng = new System.Random(20261228);
                int total = 0;
                int skipSprites = 0;
                for (int li = 0; li < layers.Count; li++)
                {
                    var d = layers[li] as Dictionary<string, object>;
                    if (d == null) continue;
                    string kind = Plugin.DictStr(d, "kind", "");
                    string sprite = Plugin.DictStr(d, "sprite", "");
                    if (string.IsNullOrEmpty(kind) || string.IsNullOrEmpty(sprite)) continue;
                    string pivotS = Plugin.DictStr(d, "pivot", "center");
                    Vector2 pivot = pivotS == "bottom" ? new Vector2(0.5f, 0f) : (pivotS == "top" ? new Vector2(0.5f, 1f) : new Vector2(0.5f, 0.5f));
                    bool flipY = Plugin.DictBool(d, "flipY", false);
                    var sp = MakeFxSprite(fxDir, sprite, pivot);
                    if (sp == null) { skipSprites++; L("scene layer sprite missing: " + sprite); continue; }
                    int count = Mathf.Clamp(Plugin.DictInt(d, "count", 8), 0, 160);
                    bool front = Plugin.DictStr(d, "layer", "back") == "front";
                    int order = Plugin.DictInt(d, "order", 10);
                    int lay = front ? sortingLayerId : sortingLayerId;
                    float alphaMin = Plugin.DictFloat(d, "alphaMin", 0.85f);
                    float alphaMax = Plugin.DictFloat(d, "alphaMax", alphaMin);
                    Color baseCol = ParseHexColor(Plugin.DictStr(d, "color", "#ffffff"));
                    float scMin = Plugin.DictFloat(d, "scaleMin", 0.4f);
                    float scMax = Plugin.DictFloat(d, "scaleMax", scMin);
                    float scroll = Plugin.DictFloat(d, "speed", 0.6f);
                    float xMin = Plugin.DictFloat(d, "xMin", -9.5f);
                    float xMax = Plugin.DictFloat(d, "xMax", 9.5f);
                    float y = Plugin.DictFloat(d, "y", 0f);
                    float yJitter = Plugin.DictFloat(d, "yJitter", 0.08f);
                    bool spreadY = Plugin.DictBool(d, "spreadY", false);
                    float yMin = Plugin.DictFloat(d, "yMin", y - yJitter);
                    float yMax = Plugin.DictFloat(d, "yMax", y + yJitter);
                    float swayA1 = Plugin.DictFloat(d, "swayA1", 2.8f);
                    float swayA2 = Plugin.DictFloat(d, "swayA2", 1.1f);
                    float swayW1 = Plugin.DictFloat(d, "swayW1", 0.75f);
                    float swayW2 = Plugin.DictFloat(d, "swayW2", 1.5f);
                    float baseRot = Plugin.DictFloat(d, "rot", 0f);
                    float rotJitter = Plugin.DictFloat(d, "rotJitter", 0f);
                    float span = xMax - xMin;
                    if (kind == "parade")
                    {
                        // 原版循环/滚动横条：无缝镜像拼接，持续横向滚动（官方场景顶部/底部小物件同款动感）
                        float stripH = Plugin.DictFloat(d, "stripH", 2.8f);
                        if (stripH < 0.2f) stripH = 2.8f;
                        float texW = sp.texture != null ? sp.texture.width : 100f;
                        float texH = sp.texture != null ? sp.texture.height : 100f;
                        float scP = stripH / Mathf.Max(1f, texH / 100f);
                        float stripW = Mathf.Max(0.4f, texW * scP / 100f);
                        float spdP = Plugin.DictFloat(d, "speed", 0.85f);
                        if (Mathf.Abs(spdP) < 0.02f) spdP = 0.85f;
                        float pPeriod = stripW * 2f;
                        float pAlpha = RfR(rng, alphaMin, alphaMax);
                        Color pcol = new Color(baseCol.r, baseCol.g, baseCol.b, pAlpha);
                        int i0 = -Mathf.CeilToInt(13f / stripW) - 1;
                        int i1 = Mathf.CeilToInt(13f / stripW) + 2;
                        if (i1 - i0 > 60) { i1 = i0 + 60; }
                        for (int pi = i0; pi <= i1; pi++)
                        {
                            bool mir = (((pi % 2) + 2) % 2) == 1;
                            var sr = Child("fx_" + sprite + "_p" + pi, sp, lay, order, pcol, pi * stripW, y, mir ? -scP : scP, scP, 0f);
                            _parade.Add(new ParadeFx { tr = sr.transform, sr = sr, idx = pi, stripW = stripW, period = pPeriod, speed = spdP, scale = scP, y = y });
                            total++;
                        }
                        L("parade " + sprite + " stripW=" + stripW.ToString("0.00") + " h=" + stripH.ToString("0.00") + " tiles=" + (i1 - i0 + 1) + " speed=" + spdP.ToString("0.00"));
                        continue;
                    }
                    for (int i = 0; i < count; i++)
                    {
                        float x = count <= 1 ? (xMin + xMax) * 0.5f : xMin + (i + 0.5f) * span / count + RfR(rng, -0.22f, 0.22f) * span / Mathf.Max(1f, count);
                        float yy = spreadY ? RfR(rng, yMin, yMax) : y + RfR(rng, -yJitter, yJitter);
                        float sc = RfR(rng, scMin, scMax);
                        float alpha = RfR(rng, alphaMin, alphaMax);
                        Color col = new Color(baseCol.r, baseCol.g, baseCol.b, alpha);
                        float r0 = baseRot + RfR(rng, -rotJitter, rotJitter);
                        float sy = flipY ? -sc : sc;
                        if (kind == "sway")
                        {
                            var sr = Child("fx_" + sprite + "_" + total, sp, lay, order + rng.Next(0, 3), col, x, yy, sc, sy, r0);
                            var item = new SwayFx { tr = sr.transform, sr = sr, baseRot = r0, a1 = RfR(rng, swayA1 * 0.7f, swayA1 * 1.15f), w1 = RfR(rng, swayW1 * 0.8f, swayW1 * 1.25f), p1 = RfR(rng, 0f, 6.283f), a2 = RfR(rng, swayA2 * 0.7f, swayA2 * 1.2f), w2 = RfR(rng, swayW2 * 0.8f, swayW2 * 1.25f), p2 = RfR(rng, 0f, 6.283f), x0 = x, y0 = yy, scroll = scroll };
                            if (front) _fgSway.Add(item);
                            else if (pivotS == "top" || flipY) _hangs.Add(item);
                            else _weeds.Add(item);
                        }
                        else if (kind == "rise")
                        {
                            float riseSpeed = Plugin.DictFloat(d, "riseSpeed", 0.35f);
                            var sr = Child("fx_" + sprite + "_" + total, sp, lay, order + rng.Next(0, 3), col, x, yy, sc, sy, r0);
                            _bubbles.Add(new BubbleFx { tr = sr.transform, sr = sr, x = x, y0 = yy, speed = riseSpeed * RfR(rng, 0.75f, 1.25f), amp = Plugin.DictFloat(d, "swayAmp", 0.3f), freq = Plugin.DictFloat(d, "swayFreq", 0.8f) * RfR(rng, 0.75f, 1.25f), phase = RfR(rng, 0f, 6.283f), alpha = alpha });
                        }
                        else if (kind == "sparkle" || kind == "glow")
                        {
                            bool spark = kind == "sparkle";
                            var sr = Child("fx_" + sprite + "_" + total, sp, lay, order + rng.Next(0, 3), col, x, yy, sc, sy, r0);
                            _glows.Add(new GlowFx { tr = sr.transform, sr = sr, x = x, y0 = yy, vy = spark ? 0f : Plugin.DictFloat(d, "riseSpeed", 0.05f), amp = Plugin.DictFloat(d, "swayAmp", 0.25f), freq = Plugin.DictFloat(d, "swayFreq", 0.7f) * RfR(rng, 0.8f, 1.2f), phase = RfR(rng, 0f, 6.283f), alpha = alpha, sparkle = spark });
                        }
                        else if (kind == "drift")
                        {
                            var sr = Child("fx_" + sprite + "_" + total, sp, lay, order + rng.Next(0, 3), col, x, yy, sc, sy, r0);
                            _petals.Add(new PetalFx { tr = sr.transform, sr = sr, x0 = x, y0 = yy, vx = Plugin.DictFloat(d, "vx", -0.35f) * RfR(rng, 0.75f, 1.25f), vy = Plugin.DictFloat(d, "vy", -0.05f) * RfR(rng, 0.75f, 1.25f), rot = r0, rotV = Plugin.DictFloat(d, "rotSpeed", 22f) * RfR(rng, 0.7f, 1.3f), amp = Plugin.DictFloat(d, "swayAmp", 0.35f), freq = Plugin.DictFloat(d, "swayFreq", 0.6f) * RfR(rng, 0.8f, 1.2f), phase = RfR(rng, 0f, 6.283f) });
                        }
                        else if (kind == "ray")
                        {
                            var sr = Child("fx_" + sprite + "_" + total, sp, lay, order + rng.Next(0, 3), col, x, yy, sc, sy, r0);
                            _rays.Add(new RayFx { tr = sr.transform, sr = sr, baseRot = r0, alpha = alpha, freq = RfR(rng, 0.35f, 0.70f), phase = RfR(rng, 0f, 6.283f) });
                        }
                        else { continue; }
                        total++;
                    }
                }
                _inited = true;
                L("SCENE fx READY layers=" + layers.Count + " objects=" + total + " skipSprites=" + skipSprites + " bgScroll=" + _bgScrollSpeed.ToString("0.00") + " bgBreathing=" + _bgBreathing + " scene=" + scenePath);
                return true;
            }
            catch (Exception e) { L("SetupScene exc " + e.GetType().Name + " " + e.Message); return false; }
        }

        /// <summary>每帧调用（自制背景存在期间）：按时间推进所有特效的位移/摆动/闪烁。</summary>
        public static void Tick(float dt)
        {
            try
            {
                if (!_inited || _root == null || !Alive(_root.gameObject)) return;
                if (dt <= 0f) return;
                if (dt > 0.05f) dt = 0.05f;
                _t += dt;
                float T = _t;
                TryFixFgLayer();
                // 背景板：整体呼吸推拉/轻晃 + 4 块镜像拼接图块连续向左滚动（主背景持续滚动，形成奔跑动感）
                if (_bgTr != null && Alive(_bgTr.gameObject))
                {
                    if (_bgBreathing)
                    {
                        float bs = 1.040f + 0.018f * Mathf.Sin(T * 0.17f) + 0.006f * Mathf.Sin(T * 0.43f + 1.1f);
                        _bgTr.localScale = new Vector3(bs, bs, 1f);
                        _bgTr.localPosition = new Vector3(0.22f * Mathf.Sin(T * 0.071f), 0.10f * Mathf.Sin(T * 0.053f + 0.8f), 0f);
                        _bgTr.localRotation = Quaternion.Euler(0f, 0f, 0.45f * Mathf.Sin(T * 0.043f + 0.4f));
                    }
                    if (_bgTiles.Count >= 2)
                    {
                        float per = _bgPeriod;
                        float off = Mathf.Repeat(T * _bgScrollSpeed, per);
                        for (int bi = 0; bi < _bgTiles.Count; bi++)
                        {
                            var bt = _bgTiles[bi];
                            if (bt != null && Alive(bt.gameObject)) bt.localPosition = new Vector3(bi * per - off, 0f, 0f);
                        }
                    }
                }
                for (int i = 0; i < _parade.Count; i++)
                {
                    var pf = _parade[i];
                    if (pf.tr == null || !Alive(pf.tr.gameObject)) continue;
                    float off = Mathf.Repeat(T * pf.speed, pf.period);
                    pf.tr.localPosition = new Vector3(pf.idx * pf.stripW - off, pf.y, 0f);
                }
                for (int i = 0; i < _hangs.Count; i++)
                {
                    var w = _hangs[i];
                    float hx = Wrap(w.x0 - w.scroll * T, -11.6f, 11.6f);
                    w.tr.localPosition = new Vector3(hx, w.y0, 0f);
                    float rz = w.baseRot + w.a1 * Mathf.Sin(w.w1 * T + w.p1) + w.a2 * Mathf.Sin(w.w2 * T + w.p2);
                    w.tr.localRotation = Quaternion.Euler(0f, 0f, rz);
                }
                for (int i = 0; i < _jellies.Count; i++)
                {
                    var j = _jellies[i];
                    float y = Wrap(j.y0 + j.vy * T, -1.3f, 6.2f);
                    float x = j.x + j.amp * Mathf.Sin(j.freq * T + j.phase);
                    float pulse = Mathf.Sin(j.pulseFreq * T + j.pulsePhase);
                    j.tr.localPosition = new Vector3(x, y, 0f);
                    j.tr.localRotation = Quaternion.Euler(0f, 0f, j.tilt + 4f * Mathf.Sin(j.freq * 1.3f * T + j.phase));
                    j.tr.localScale = new Vector3(j.baseScale * (1f + 0.065f * pulse), j.baseScale * (1f - 0.05f * pulse), 1f);
                    float fade = Mathf.Clamp01((y + 1.3f) / 0.9f) * Mathf.Clamp01((6.2f - y) / 0.9f);
                    var cj = j.sr.color; cj.a = j.alpha * fade; j.sr.color = cj;
                }
                for (int i = 0; i < _fishes.Count; i++)
                {
                    var f = _fishes[i];
                    float x = Wrap(f.x0 + f.dir * f.speed * T, -11.4f, 11.4f);
                    float ang = f.wobFreq * T + f.phase;
                    float y = f.y + f.wobAmp * Mathf.Sin(ang);
                    f.tr.localPosition = new Vector3(x, y, 0f);
                    f.tr.localRotation = Quaternion.Euler(0f, 0f, f.dir * 5f * Mathf.Cos(ang));
                    float edge = Mathf.Min(x + 11.4f, 11.4f - x);
                    float fade = Mathf.Clamp01(edge / 1.1f);
                    var cf = f.sr.color; cf.a = f.alpha * fade; f.sr.color = cf;
                }
                for (int i = 0; i < _fgSway.Count; i++)
                {
                    var w = _fgSway[i];
                    float fx = Wrap(w.x0 - w.scroll * T, -11.8f, 11.8f);
                    w.tr.localPosition = new Vector3(fx, w.y0, 0f);
                    float rz = w.baseRot + w.a1 * Mathf.Sin(w.w1 * T + w.p1) + w.a2 * Mathf.Sin(w.w2 * T + w.p2);
                    w.tr.localRotation = Quaternion.Euler(0f, 0f, rz);
                }
                for (int i = 0; i < _bubbles.Count; i++)
                {
                    var b = _bubbles[i];
                    float y = Wrap(b.y0 + b.speed * T, -HalfH - 0.25f, HalfH + 0.25f);
                    float x = b.x + b.amp * Mathf.Sin(b.freq * T + b.phase);
                    b.tr.localPosition = new Vector3(x, y, 0f);
                    float fade = Mathf.Clamp01((y + HalfH + 0.25f) / 0.95f) * Mathf.Clamp01((HalfH + 0.25f - y) / 1.0f);
                    var c = b.sr.color; c.a = b.alpha * fade; b.sr.color = c;
                }
                for (int i = 0; i < _glows.Count; i++)
                {
                    var g = _glows[i];
                    if (g.sparkle)
                    {
                        float s = Mathf.Sin(g.freq * T + g.phase);
                        float k = s > 0f ? Mathf.Pow(s, 2.2f) : 0f;
                        var c = g.sr.color; c.a = g.alpha * (0.12f + 0.88f * k); g.sr.color = c;
                        float sc = 1f + 0.10f * k;
                        var s0 = g.tr.localScale; g.tr.localScale = new Vector3(s0.x, s0.y, 1f);
                    }
                    else
                    {
                        float y = Wrap(g.y0 + g.vy * T, -HalfH - 0.2f, HalfH + 0.2f);
                        float x = g.x + g.amp * Mathf.Sin(g.freq * T + g.phase);
                        g.tr.localPosition = new Vector3(x, y, 0f);
                        var c = g.sr.color; c.a = g.alpha * (0.55f + 0.45f * Mathf.Sin(g.freq * 1.7f * T + g.phase * 1.3f)); g.sr.color = c;
                    }
                }
                for (int i = 0; i < _weeds.Count; i++)
                {
                    var w = _weeds[i];
                    float wx = Wrap(w.x0 - w.scroll * T, -11.4f, 11.4f);
                    w.tr.localPosition = new Vector3(wx, w.y0, 0f);
                    float rz = w.baseRot + w.a1 * Mathf.Sin(w.w1 * T + w.p1) + w.a2 * Mathf.Sin(w.w2 * T + w.p2);
                    w.tr.localRotation = Quaternion.Euler(0f, 0f, rz);
                }
                for (int i = 0; i < _petals.Count; i++)
                {
                    var p = _petals[i];
                    float x = Wrap(p.x0 + p.vx * T, -HalfW - 0.4f, HalfW + 0.4f);
                    float y = Wrap(p.y0 + p.vy * T + p.amp * Mathf.Sin(p.freq * T + p.phase), -4.7f, 5.1f);
                    p.tr.localPosition = new Vector3(x, y, 0f);
                    p.tr.localRotation = Quaternion.Euler(0f, 0f, p.rot + p.rotV * T);
                }
                for (int i = 0; i < _rays.Count; i++)
                {
                    var r = _rays[i];
                    float a = r.alpha * (0.70f + 0.30f * Mathf.Sin(r.freq * T + r.phase));
                    var c = r.sr.color; c.a = a; r.sr.color = c;
                    r.tr.localRotation = Quaternion.Euler(0f, 0f, r.baseRot + 1.4f * Mathf.Sin(0.21f * T + r.phase));
                }
            }
            catch (Exception e) { L("tick exc " + e.Message); }
        }
    }

    /// <summary>舞台背景诊断 / 自定义背景场景（先 dump 原版主题层级）。</summary>
    /// <summary>自制舞台音符净化：去掉原版夜景主题自带的暗色雾晕（Noteshadow 精灵 + smokeAlpha 暗色烟雾粒子），
    /// 它们在亮色海底背景上会显成一团黑雾。保留粉色/青色的 circle 与 smokeAdditive 高光粒子。</summary>
    /// <summary>自定义曲目结束动画（2026-12-28）：
    /// 歌曲最后约 3 秒，屏幕叠加 UI 角色从左侧一路向右奔跑、起跳、飞出屏幕，随后原有结算画面正常出现。
    /// 由 manifest 的 endAnim/endDir/duration 控制（仅自制曲、仅启用时生效）；重开/切歌自动重置。</summary>
    public static class StageEndAnim
    {
        static void L(string s) { try { Plugin.L.LogInfo("[EndAnim] " + s); } catch { } }
        static bool Alive(UnityEngine.Object o) { try { return o != null; } catch { return false; } }
        static readonly Dictionary<string, Sprite> _spriteCache = new Dictionary<string, Sprite>();
        static GameObject _root;
        static UnityEngine.UI.Image _img;
        static RectTransform _rt;
        static string _activeKey = "";
        static string _endDir = "";
        static bool _started;
        static float _t;
        static float _baseY, _size, _sc;
        static int _lastFrame = -1;

        static Sprite GetFrame(string dir, string name)
        {
            try
            {
                string key = dir + "|" + name;
                Sprite sp;
                if (_spriteCache.TryGetValue(key, out sp) && sp != null) return sp;
                string path = System.IO.Path.Combine(dir, name + ".rgba");
                if (!System.IO.File.Exists(path)) return null;
                var tex = StageTerrain.LoadRawRgbaTexture(path, "SW_end_" + name);
                if (tex == null) return null;
                tex.wrapMode = TextureWrapMode.Clamp; tex.filterMode = FilterMode.Bilinear;
                sp = Sprite.Create(tex, new Rect(0f, 0f, (float)tex.width, (float)tex.height), new Vector2(0.5f, 0.5f), 100f, 0, SpriteMeshType.FullRect);
                sp.name = "SW_end_" + name;
                _spriteCache[key] = sp;
                return sp;
            }
            catch (Exception e) { L("frame " + name + " fail: " + e.Message); return null; }
        }

        static void DestroyOverlay()
        {
            try { if (_root != null && Alive(_root)) UnityEngine.Object.Destroy(_root); } catch { }
            _root = null; _img = null; _rt = null; _lastFrame = -1;
        }

        static void ResetState()
        {
            DestroyOverlay();
            _activeKey = ""; _endDir = ""; _started = false; _t = 0f;
        }

        public static void Tick()
        {
            try
            {
                var igg = AudioOverride.FindIngame();
                string sk = !string.IsNullOrEmpty(Plugin.PendingStageKey) ? Plugin.PendingStageKey : Plugin.CurrentStageKey;
                if (igg == null || igg.Pointer == IntPtr.Zero || string.IsNullOrEmpty(sk))
                {
                    if (_activeKey != "" || _root != null) ResetState();
                    return;
                }
                Plugin.SongDef sd;
                if (!Plugin.SongByKey.TryGetValue(sk, out sd) || sd.endAnim == 0 || sd.duration <= 4.5f || string.IsNullOrEmpty(sd.endDir))
                {
                    if (_activeKey != "" || _root != null) ResetState();
                    return;
                }
                if (_activeKey != sk)
                {
                    ResetState();
                    _activeKey = sk; _endDir = sd.endDir;
                }
                float ct = 0f;
                try { ct = igg.currentTime; } catch { return; }
                float startAt = Mathf.Max(1.0f, sd.duration - 3.25f);
                // 死亡/重新开始/回到开头：时间回退，重置，保证下一轮还会再播
                if (ct < startAt - 1.6f && (_started || _root != null))
                {
                    _started = false; _t = 0f; DestroyOverlay();
                    L("reset (time back to " + ct.ToString("0.00") + ")");
                }
                if (!_started && ct >= startAt)
                {
                    _started = true; _t = 0f;
                    BuildOverlay();
                    L("start at cur=" + ct.ToString("0.00") + " dur=" + sd.duration.ToString("0.00") + " dir=" + _endDir);
                }
                if (_root != null)
                {
                    if (!Alive(_root)) { _root = null; _img = null; _rt = null; return; }
                    _t += Time.deltaTime;
                    Animate();
                    if (_t >= 3.2f) { DestroyOverlay(); L("finished overlay hidden"); }
                }
            }
            catch (Exception e) { if (Time.frameCount % 600 == 0) L("tick exc " + e.GetType().Name + " " + e.Message); }
        }

        static void BuildOverlay()
        {
            try
            {
                DestroyOverlay();
                var first = GetFrame(_endDir, "run_0");
                if (first == null) { L("no frame run_0 in " + _endDir); return; }
                _sc = Mathf.Max(1f, Screen.height / 1080f);
                _size = 300f * _sc;
                _baseY = Mathf.Clamp(Screen.height * 0.235f, 120f * _sc, Screen.height * 0.35f);
                _root = new GameObject("SongWorkshopEndAnim");
                var cv = _root.AddComponent<Canvas>();
                cv.renderMode = RenderMode.ScreenSpaceOverlay;
                cv.sortingOrder = 800;
                var imgGo = new GameObject("Runner");
                imgGo.transform.SetParent(_root.transform, false);
                _rt = imgGo.GetComponent<RectTransform>();
                if (_rt == null) _rt = imgGo.AddComponent<RectTransform>();
                _img = imgGo.AddComponent<UnityEngine.UI.Image>();
                _img.sprite = first;
                _img.color = Color.white;
                _img.raycastTarget = false;
                _img.preserveAspect = true;
                _rt.anchorMin = Vector2.zero; _rt.anchorMax = Vector2.zero;
                _rt.pivot = new Vector2(0.5f, 0.5f);
                _rt.sizeDelta = new Vector2(_size, _size);
                _rt.anchoredPosition = new Vector2(-_size * 0.7f, _baseY);
                _rt.localRotation = Quaternion.identity;
                L("overlay built " + _size.ToString("0") + "px baseY=" + _baseY.ToString("0"));
            }
            catch (Exception e) { L("build fail " + e.GetType().Name + " " + e.Message); DestroyOverlay(); }
        }

        static void Animate()
        {
            if (_root == null || _rt == null || _img == null) return;
            float t = _t;
            float totalRun = 3.0f;
            float p = Mathf.Clamp01(t / totalRun);
            float x = Mathf.Lerp(-_size * 0.72f, Screen.width + _size * 0.72f, p);
            float jumpStart = 1.95f, jumpEnd = 2.85f;
            float y = _baseY;
            bool jumping = t >= jumpStart && t <= jumpEnd;
            Sprite sp;
            if (jumping)
            {
                float jp = (t - jumpStart) / (jumpEnd - jumpStart);
                float arc = 4f * jp * (1f - jp);
                y += arc * 220f * _sc;
                sp = GetFrame(_endDir, "jump");
                if (sp == null) sp = GetFrame(_endDir, "run_1");
                _rt.localRotation = Quaternion.Euler(0f, 0f, Mathf.Lerp(-10f, 14f, jp));
            }
            else
            {
                if (!_started) return;
                int fi = Mathf.FloorToInt(t * 11f) % 4;
                string fn = "run_" + fi;
                sp = GetFrame(_endDir, fn);
                if (sp == null) sp = GetFrame(_endDir, "run_0");
                y += Mathf.Abs(Mathf.Sin(t * 19f)) * 10f * _sc;
                _rt.localRotation = Quaternion.Euler(0f, 0f, Mathf.Lerp(-3f, 4f, 0.5f + 0.5f * Mathf.Sin(t * 18f)));
            }
            if (sp != null && sp != _img.sprite) _img.sprite = sp;
            _rt.anchoredPosition = new Vector2(x, y);
            float alpha = 1f;
            if (t > 2.85f) alpha = Mathf.Clamp01(1f - (t - 2.85f) / 0.30f);
            var c = _img.color; c.a = alpha; _img.color = c;
        }
    }

    public static class StageNoteClean
    {
        static void L(string s) { try { Plugin.L.LogInfo("[NoteClean] " + s); } catch { } }
        static readonly List<SpriteRenderer> _shadows = new List<SpriteRenderer>();
        static readonly List<ParticleSystemRenderer> _smokes = new List<ParticleSystemRenderer>();
        static Transform _root;
        static bool _logged;
        static int _lastTryFrame = -100;

        public static void Cleanup()
        {
            _shadows.Clear(); _smokes.Clear(); _root = null; _logged = false; _lastTryFrame = -100;
        }

        static bool Alive(UnityEngine.Object o) { try { return o != null; } catch { return false; } }

        public static void Tick()
        {
            try
            {
                if (_root == null || !Alive(_root.gameObject))
                {
                    _root = null;
                    if (Time.frameCount - _lastTryFrame < 30) return;
                    _lastTryFrame = Time.frameCount;
                    if (!Scan()) return;
                }
                for (int i = 0; i < _shadows.Count; i++)
                {
                    var sr = _shadows[i];
                    if (sr != null && sr.Pointer != IntPtr.Zero && sr.enabled) sr.enabled = false;
                }
                for (int i = 0; i < _smokes.Count; i++)
                {
                    var pr = _smokes[i];
                    if (pr != null && pr.Pointer != IntPtr.Zero && pr.enabled) pr.enabled = false;
                }
            }
            catch { }
        }

        static bool Scan()
        {
            try
            {
                Transform root = null;
                var mr = UnityEngine.GameObject.Find("MapRoot(Clone)");
                if (mr != null && mr.Pointer != IntPtr.Zero)
                {
                    var br = mr.transform.Find("BlockRoot");
                    root = (br != null && br.Pointer != IntPtr.Zero) ? br : mr.transform;
                }
                if (root == null || root.Pointer == IntPtr.Zero)
                {
                    var br2 = UnityEngine.GameObject.Find("BlockRoot");
                    if (br2 != null && br2.Pointer != IntPtr.Zero) root = br2.transform;
                }
                if (root == null || root.Pointer == IntPtr.Zero) return false;
                _root = root;
                _shadows.Clear(); _smokes.Clear();
                var srs = root.GetComponentsInChildren<SpriteRenderer>(true);
                if (srs != null)
                {
                    for (int i = 0; i < srs.Length; i++)
                    {
                        var sr = srs[i];
                        if (sr == null || sr.Pointer == IntPtr.Zero) continue;
                        string sn = "";
                        try { var sp = sr.sprite; if (sp != null && sp.Pointer != IntPtr.Zero) sn = sp.name; } catch { }
                        if (sn.IndexOf("noteshadow", StringComparison.OrdinalIgnoreCase) >= 0)
                        {
                            _shadows.Add(sr);
                            sr.enabled = false;
                        }
                    }
                }
                var prs = root.GetComponentsInChildren<ParticleSystemRenderer>(true);
                if (prs != null)
                {
                    for (int i = 0; i < prs.Length; i++)
                    {
                        var pr = prs[i];
                        if (pr == null || pr.Pointer == IntPtr.Zero) continue;
                        string low = "";
                        try
                        {
                            var m = pr.sharedMaterial;
                            if (m != null && m.Pointer != IntPtr.Zero)
                            {
                                low = m.name;
                                var mt = m.mainTexture;
                                if (mt != null && mt.Pointer != IntPtr.Zero) low += " " + mt.name;
                            }
                        }
                        catch { }
                        if (low.IndexOf("smokealpha", StringComparison.OrdinalIgnoreCase) >= 0)
                        {
                            _smokes.Add(pr);
                            pr.enabled = false;
                        }
                    }
                }
                if (!_logged)
                {
                    _logged = true;
                    L("note clean ready shadows=" + _shadows.Count + " smokes=" + _smokes.Count + " root=" + root.name);
                }
                return true;
            }
            catch (Exception e)
            {
                if (!_logged) { _logged = true; L("scan exc " + e.GetType().Name + " " + e.Message); }
                return false;
            }
        }
    }

    public static class StageBg
    {
        static void L(string s) { try { Plugin.L.LogInfo("[StageBg] " + s); } catch { } }

        // ───────── 自制背景场景（2026-12-26）─────────
        // 原版舞台背景 = ForestBackground（IngameScene/.../CameraTrackingRoot/CameraTrackingRoot 下）：
        //   Quiet/Regular/Climax 三套 19.2x10.8 全屏底图（SpriteBackground 层 order 0）+ Common 下的视差树/云/灌木循环。
        // 自制背景：把 ForestBackground 的直接子物体全部隐藏，再在同一个父级下生成一张 1920x1080 Sprite
        //   （复制原底图的世界位置、尺寸、sortingLayer/order），随镜头根节点一起移动，直接替换原版森林场景。
        //   歌曲结束切场景时随场景自动销毁；离开舞台时也会 Cleanup 还原，不影响官方曲/选曲界面。
        static StageDecoController customCtl;
        static FFThemeBackground customBg;
        static GameObject customGo;
        static readonly List<GameObject> customHidden = new List<GameObject>();
        static readonly Dictionary<string, Sprite> CustomBgCache = new Dictionary<string, Sprite>();
        static int lastFindCustomFrame = -100;
        static int lastCustomErrFrame;
        static int applyFrame = -1;
        static int diagNotesStep;
        static string appliedKey = "";

        static bool Alive(UnityEngine.Object o) { try { return o != null; } catch { return false; } }

        public static void CleanupCustom()
        {
            try
            {
                for (int i = 0; i < customHidden.Count; i++)
                {
                    var g = customHidden[i];
                    try { if (g != null && g.Pointer != IntPtr.Zero) g.SetActive(true); } catch { }
                }
                customHidden.Clear();
                try { StageFx.Cleanup(); } catch { }
                try { StageNoteClean.Cleanup(); } catch { }
                if (customGo != null && customGo.Pointer != IntPtr.Zero) { try { UnityEngine.Object.Destroy(customGo); } catch { } }
                customGo = null;
                customBg = null;
                appliedKey = "";
                try { StageTerrain.RestoreAll(); } catch { }
            }
            catch { }
        }

        static Sprite GetCustomBgSprite(string songKey, string path)
        {
            try
            {
                string ck = songKey + "#bg";
                Sprite sp;
                if (CustomBgCache.TryGetValue(ck, out sp))
                {
                    if (sp != null) return sp;
                    CustomBgCache.Remove(ck);
                }
                if (string.IsNullOrEmpty(path) || !System.IO.File.Exists(path)) return null;
                byte[] raw = System.IO.File.ReadAllBytes(path);
                if (raw.Length < 8) { L("bg raw too small: " + path); return null; }
                int w = BitConverter.ToInt32(raw, 0);
                int h = BitConverter.ToInt32(raw, 4);
                int need = w * h * 4;
                if (w <= 0 || h <= 0 || w > 4096 || h > 4096 || raw.Length - 8 < need) { L("bg raw header bad: " + w + "x" + h + " len=" + raw.Length); return null; }
                var tex = new Texture2D(w, h, TextureFormat.RGBA32, false);
                var handle = System.Runtime.InteropServices.GCHandle.Alloc(raw, System.Runtime.InteropServices.GCHandleType.Pinned);
                try
                {
                    System.IntPtr p = new System.IntPtr(handle.AddrOfPinnedObject().ToInt64() + 8);
                    tex.LoadRawTextureData(p, need);
                    tex.Apply(false, false);
                }
                finally { handle.Free(); }
                sp = Sprite.Create(tex, new Rect(0f, 0f, (float)w, (float)h), new Vector2(0.5f, 0.5f), 100f);
                CustomBgCache[ck] = sp;
                L("custom bg texture loaded: " + songKey + " " + w + "x" + h + " <- " + path);
                return sp;
            }
            catch (Exception e) { L("bg texture fail: " + e.GetType().Name + " " + e.Message); return null; }
        }

        static void ApplyCustom(Plugin.SongDef sd, FFThemeBackground bg, SpriteRenderer refSr)
        {
            Sprite sp = GetCustomBgSprite(sd.key, sd.bgRaw);
            if (sp == null) return;
            var bt = bg.transform;
            var hiddenNames = new List<string>();
            // 1) 隐藏原版森林背景（Quiet/Regular/Climax 底图 + Common 视差树云灌木）
            for (int i = 0; i < bt.childCount; i++)
            {
                var ch = bt.GetChild(i);
                if (ch == null) continue;
                var cg = ch.gameObject;
                if (cg != null && cg.activeSelf)
                {
                    customHidden.Add(cg);
                    hiddenNames.Add(ch.name);
                    cg.SetActive(false);
                }
            }
            // 2) 生成自制背景 Sprite，挂到 ForestBackground 下（同位置同尺寸）
            var go = new GameObject("SongWorkshopCustomBg");
            go.transform.SetParent(bt, false);
            var parentScale = bt.lossyScale;
            float sx = refSr.bounds.size.x / Mathf.Max(0.001f, sp.bounds.size.x * Mathf.Abs(parentScale.x));
            float sy = refSr.bounds.size.y / Mathf.Max(0.001f, sp.bounds.size.y * Mathf.Abs(parentScale.y));
            Vector3 lp = bt.InverseTransformPoint(refSr.bounds.center);
            go.transform.localPosition = new Vector3(lp.x, lp.y, lp.z);
            go.transform.localRotation = Quaternion.identity;
            go.transform.localScale = new Vector3(sx, sy, 1f);
            // 背景板单独放容器，内部 4 块镜像图块横向拼接、持续向左滚动；容器做呼吸推拉/微倾（StageFx.Tick 驱动）
            int layerId = refSr.sortingLayerID;
            int orderId = refSr.sortingOrder;
            var bgGo = new GameObject("SongWorkshopCustomBgSprite");
            bgGo.transform.SetParent(go.transform, false);
            bgGo.transform.localPosition = Vector3.zero;
            bgGo.transform.localRotation = Quaternion.identity;
            bgGo.transform.localScale = Vector3.one;
            float tilePeriod = sp.bounds.size.x * 0.992f; // 0.8% 重叠，消除相邻图块接缝处的采样细线
            Transform[] bgTiles = new Transform[3];
            for (int ti = 0; ti < bgTiles.Length; ti++)
            {
                var tileGo = new GameObject("SongWorkshopCustomBgTile" + ti);
                tileGo.transform.SetParent(bgGo.transform, false);
                tileGo.transform.localPosition = new Vector3(ti * tilePeriod, 0f, 0f);
                tileGo.transform.localRotation = Quaternion.identity;
                tileGo.transform.localScale = Vector3.one;
                var tsr = tileGo.AddComponent<SpriteRenderer>();
                tsr.sprite = sp;
                tsr.sortingLayerID = layerId;
                tsr.sortingOrder = orderId;
                tsr.color = Color.white;
                tsr.flipX = false; // 无缝循环贴图（首尾交叉淡入）→ 同向拼接连续滚动
                bgTiles[ti] = tileGo.transform;
            }
            customGo = go;
            customBg = bg;
            appliedKey = sd.key;
            applyFrame = Time.frameCount; diagNotesStep = 0;
            L("custom bg APPLIED key=" + sd.key + " sprite=" + sp.name + " refBounds=" + refSr.bounds.size.x.ToString("0.00") + "x" + refSr.bounds.size.y.ToString("0.00") + " localPos=" + lp.x.ToString("0.00") + "," + lp.y.ToString("0.00") + "," + lp.z.ToString("0.00") + " scale=" + sx.ToString("0.000") + "," + sy.ToString("0.000") + " layer=" + refSr.sortingLayerName + "(" + layerId + ") order=" + orderId + " hidden=" + string.Join(",", hiddenNames.ToArray()));
            try { StageTerrain.SetBgDir(System.IO.Path.GetDirectoryName(sd.bgRaw)); } catch { }
            try { StageFx.Setup(go.transform, System.IO.Path.Combine(System.IO.Path.GetDirectoryName(sd.bgRaw), "fx"), layerId, sd.scene); } catch (Exception fe) { L("StageFx setup exc: " + fe.Message); }
            try { StageFx.SetBgScroll(bgGo.transform, bgTiles, tilePeriod); } catch { }
            try { StageTerrain.Tick(customCtl, sd.key); } catch { }
        }

        /// <summary>官方原版场景模式（scene="official:N"）：修复植入曲主题分段被截断为 5 秒导致主题预制体失活的问题。</summary>
        static int lastOfficialTryFrame = -100;
        static int lastOfficialLogFrame = -100;
        static void TickOfficial(Plugin.SongDef sd)
        {
            if (customCtl == null || !Alive(customCtl))
            {
                customCtl = null;
                if (Time.frameCount - lastFindCustomFrame < 20) return;
                lastFindCustomFrame = Time.frameCount;
                var o = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<StageDecoController>());
                if (o == null || o.Pointer == IntPtr.Zero) return;
                customCtl = o.TryCast<StageDecoController>();
                if (customCtl == null) return;
            }
            var segs = customCtl.themeSegments;
            if (segs == null || segs.Count == 0) return;
            float dur = sd.duration > 1.0 ? (float)sd.duration + 30f : 3600f;
            float needMin = sd.duration > 1.0 ? (float)sd.duration - 0.5f : 3600f;
            bool extended = false;
            for (int i = 0; i < segs.Count; i++)
            {
                var s = segs[i];
                if (s == null) continue;
                if (s.EndTime < needMin) { s.EndTime = dur; extended = true; }
            }
            if (extended && Time.frameCount - lastOfficialLogFrame > 90)
            {
                lastOfficialLogFrame = Time.frameCount;
                L("official theme extend segments count=" + segs.Count + " end=" + dur.ToString("0") + " theme=" + segs[0].ThemeType);
            }
            var act = customCtl.activeThemeSegment;
            bool dead = act == null || act.ThemeInstance == null || !act.ThemeInstance.gameObject.activeInHierarchy;
            if (dead && Time.frameCount - lastOfficialTryFrame >= 30)
            {
                lastOfficialTryFrame = Time.frameCount;
                try
                {
                    var th0 = segs[0] != null ? segs[0].ThemeInstance : null;
                    string pre = th0 != null ? (th0.name + " self=" + th0.gameObject.activeSelf + " hier=" + th0.gameObject.activeInHierarchy + " parent=" + (th0.transform.parent != null ? th0.transform.parent.name + "/" + th0.transform.parent.gameObject.activeInHierarchy : "null")) : "null";
                    if (th0 != null && th0.Pointer != IntPtr.Zero)
                    {
                        th0.gameObject.SetActive(true);
                        try { var sp0 = th0.spriteShape; if (sp0 != null && sp0.Pointer != IntPtr.Zero) sp0.gameObject.SetActive(true); } catch { }
                    }
                    customCtl.ActivateThemeSegment(0, false);
                    string post = th0 != null ? ("self=" + th0.gameObject.activeSelf + " hier=" + th0.gameObject.activeInHierarchy) : "null";
                    L("official theme activate called idx=" + customCtl.currentThemeSegmentIndex + " active=" + (customCtl.activeThemeSegment != null) + " pre[" + pre + "] post[" + post + "]");
                }
                catch (Exception e) { try { L("official theme activate exc " + e.GetType().Name + " " + e.Message); } catch { } }
            }
        }

        // 借用隐藏测试轨 track.theaterdoll（原曲《Lumina Lumina》/Claris）时，原曲自带的歌词语音字卡
        // （世界空间 "LUMINA" / "Claris" 大字）会随原曲舞台预制体一起出现，和自制曲完全不符；每 15 帧扫一次并隐藏。
        static int lastLyricScanFrame = -100;
        static readonly HashSet<int> lyricHiddenIds = new HashSet<int>();
        static void HideOfficialLyrics()
        {
            try
            {
                if (Time.frameCount - lastLyricScanFrame < 15) return;
                lastLyricScanFrame = Time.frameCount;
                var arr = UnityEngine.Object.FindObjectsOfType(Il2CppInterop.Runtime.Il2CppType.Of<TMPro.TMP_Text>(), true);
                if (arr == null) return;
                for (int i = 0; i < arr.Length; i++)
                {
                    TMPro.TMP_Text tt = null;
                    try { tt = arr[i].TryCast<TMPro.TMP_Text>(); } catch { }
                    if (tt == null || tt.Pointer == IntPtr.Zero) continue;
                    string txt = "";
                    try { txt = tt.text ?? ""; } catch { }
                    if (txt.IndexOf("LUMINA", StringComparison.OrdinalIgnoreCase) < 0 && txt.IndexOf("CLARIS", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    var go = tt.gameObject;
                    if (go == null || go.Pointer == IntPtr.Zero) continue;
                    int id = 0; try { id = go.GetInstanceID(); } catch { }
                    bool act = false; try { act = go.activeInHierarchy; } catch { }
                    if (!act) continue;
                    if (lyricHiddenIds.Add(id)) L("hide original-track lyric card: '" + txt.Replace("\n", " ") + "' path=" + PathOf(go.transform));
                    try { go.SetActive(false); } catch { }
                }
                // 仅保留 TMPro 扫描（TextMesh 不在该游戏裁剪后的 interop 程序集里）
            }
            catch (Exception e) { try { L("HideOfficialLyrics err " + e.Message); } catch { } }
        }

        /// <summary>每帧调用：舞台里当前自制曲带 bgRaw 时，等 StageDecoController/ForestBackground 就绪后替换为自制背景；否则清理还原。</summary>
        public static void TickCustom()
        {
            try
            {
                string sk = !string.IsNullOrEmpty(Plugin.PendingStageKey) ? Plugin.PendingStageKey : Plugin.CurrentStageKey;
                Plugin.SongDef sd = null;
                bool want = !string.IsNullOrEmpty(sk) && Plugin.SongByKey.TryGetValue(sk, out sd) && !string.IsNullOrEmpty(sd.bgRaw);
                if (!want)
                {
                    if (customBg != null || customGo != null || customHidden.Count > 0 || !string.IsNullOrEmpty(appliedKey)) { CleanupCustom(); customCtl = null; }
                    if (sd != null && !string.IsNullOrEmpty(sd.scene) && sd.scene.StartsWith("official:")) TickOfficial(sd);
                    return;
                }
                // 已经应用且仍是同一首歌、舞台没换 → 保持地形同步后返回
                if (customBg != null && appliedKey == sd.key)
                {
                    if (Alive(customBg)) { try { StageTerrain.Tick(customCtl, sd.key); } catch { } try { StageFx.Tick(Time.deltaTime); } catch { } try { StageNoteClean.Tick(); } catch { } try { HideOfficialLyrics(); } catch { }
                        return;
                    }
                    // 旧舞台销毁（Unity 判空）→ 清理缓存引用后等新场景
                    CleanupCustom(); customCtl = null;
                }
                // 切歌（当前舞台还挂着上一首的自定义背景，例如先打安岛再打死别）→ 先彻底还原再按新歌重新应用
                if (customBg != null || customGo != null || customHidden.Count > 0 || (!string.IsNullOrEmpty(appliedKey) && appliedKey != sd.key))
                {
                    L("scene key changed -> reapply: applied='" + appliedKey + "' now='" + sd.key + "'");
                    CleanupCustom(); customCtl = null; lastFindCustomFrame = -100;
                }
                if (customCtl == null || !Alive(customCtl))
                {
                    customCtl = null;
                    if (Time.frameCount - lastFindCustomFrame < 20) return;
                    lastFindCustomFrame = Time.frameCount;
                    var o = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<StageDecoController>());
                    if (o == null || o.Pointer == IntPtr.Zero) return;
                    customCtl = o.TryCast<StageDecoController>();
                    if (customCtl == null) return;
                }
                FFThemeBackground bg = null;
                try { bg = customCtl.ffThemeBackground; } catch { }
                if (bg == null || bg.Pointer == IntPtr.Zero)
                {
                    try
                    {
                        var ts = customCtl.activeThemeSegment;
                        if (ts != null && ts.Pointer != IntPtr.Zero)
                        {
                            var th = ts.ThemeInstance;
                            if (th != null && th.Pointer != IntPtr.Zero) bg = th.background;
                        }
                    }
                    catch { }
                }
                if (bg == null || bg.Pointer == IntPtr.Zero) return;
                var bt = bg.transform;
                if (bt == null || bt.childCount <= 0) return;
                // 找一张原版 SpriteBackground 层的底图做位置/尺寸/排序参照（Quiet/Regular/Climax 都是 19.2x10.8）
                SpriteRenderer refSr = null;
                for (int i = 0; i < bt.childCount && refSr == null; i++)
                {
                    var ch = bt.GetChild(i);
                    if (ch == null) continue;
                    var srs = ch.GetComponentsInChildren<SpriteRenderer>(true);
                    if (srs == null) continue;
                    for (int k = 0; k < srs.Length; k++)
                    {
                        var s = srs[k];
                        if (s != null && s.Pointer != IntPtr.Zero && s.sortingLayerName == "SpriteBackground") { refSr = s; break; }
                    }
                }
                if (refSr == null) return; // 等原版背景实体生成完再替换
                ApplyCustom(sd, bg, refSr);
                try { HideOfficialLyrics(); } catch { }
            }
            catch (Exception e)
            {
                try { int tk = Time.frameCount; if (tk - lastCustomErrFrame > 300) { lastCustomErrFrame = tk; L("TickCustom exc: " + e.GetType().Name + " " + e.Message); } } catch { }
            }
        }

        /// <summary>临时诊断：列出舞台内可疑的暗色/音符相关 SpriteRenderer 与 ParticleSystem，定位音符黑雾来源。</summary>
        static void DiagNotes(int step)
        {
            try
            {
                var arr = UnityEngine.Object.FindObjectsOfType(Il2CppInterop.Runtime.Il2CppType.Of<SpriteRenderer>(), true);
                L("DIAGSR step=" + step + " total=" + (arr == null ? -1 : arr.Length));
                if (arr != null)
                {
                    int shown = 0;
                    for (int i = 0; i < arr.Length && shown < 80; i++)
                    {
                        SpriteRenderer sr = null;
                        try { sr = arr[i].TryCast<SpriteRenderer>(); } catch { }
                        if (sr == null || sr.Pointer == IntPtr.Zero) continue;
                        bool act = false; try { act = sr.gameObject.activeInHierarchy && sr.enabled; } catch { }
                        if (!act) continue;
                        string path = PathOf(sr.transform);
                        string sn = "null", tn = "null", mat = "null", sh = "null";
                        try { var sp = sr.sprite; if (sp != null && sp.Pointer != IntPtr.Zero) { sn = sp.name; var tex = sp.texture; if (tex != null && tex.Pointer != IntPtr.Zero) tn = tex.name; } } catch { }
                        try { var m = sr.sharedMaterial; if (m != null && m.Pointer != IntPtr.Zero) { mat = m.name; var s = m.shader; if (s != null && s.Pointer != IntPtr.Zero) sh = s.name; } } catch { }
                        Color c = sr.color;
                        float mx = Mathf.Max(c.r, Mathf.Max(c.g, c.b));
                        bool dark = mx < 0.55f && c.a > 0.02f;
                        string low = (path + " " + sn + " " + tn).ToLowerInvariant();
                        if (low.Contains("simultaneousline") || low.Contains("songworkshopstagefx")) continue;
                        bool kw = low.Contains("note") || low.Contains("crystal") || low.Contains("orb") || low.Contains("deco") || low.Contains("effect") || low.Contains("shadow") || low.Contains("smoke") || low.Contains("aura") || low.Contains("guide") || low.Contains("back");
                        if (!dark && !kw) continue;
                        Vector3 wp = sr.transform.position;
                        L("DIAGSR[" + shown + "] " + (dark ? "DARK " : "") + path + " | sp=" + sn + " tex=" + tn + " col=" + c.r.ToString("0.00") + "," + c.g.ToString("0.00") + "," + c.b.ToString("0.00") + "," + c.a.ToString("0.00") + " layer=" + sr.sortingLayerName + "(" + sr.sortingLayerID + ") ord=" + sr.sortingOrder + " mat=" + mat + " sh=" + sh + " wpos=" + wp.x.ToString("0.00") + "," + wp.y.ToString("0.00") + "," + wp.z.ToString("0.00") + " scale=" + sr.transform.lossyScale.x.ToString("0.00") + "," + sr.transform.lossyScale.y.ToString("0.00"));
                        shown++;
                    }
                    L("DIAGSR shown=" + shown);
                }
                try
                {
                    var psArr = UnityEngine.Object.FindObjectsOfType(Il2CppInterop.Runtime.Il2CppType.Of<UnityEngine.ParticleSystem>(), true);
                    L("DIAGPS total=" + (psArr == null ? -1 : psArr.Length));
                    if (psArr != null)
                    {
                        int shown = 0;
                        var seenSuf = new HashSet<string>();
                        for (int i = 0; i < psArr.Length && shown < 60; i++)
                        {
                            UnityEngine.ParticleSystem ps = null;
                            try { ps = psArr[i].TryCast<UnityEngine.ParticleSystem>(); } catch { }
                            if (ps == null || ps.Pointer == IntPtr.Zero) continue;
                            bool act = false; try { act = ps.gameObject.activeInHierarchy; } catch { }
                            if (!act) continue;
                            string path = PathOf(ps.transform);
                            if (!path.StartsWith("MapRoot")) continue;
                            bool playing = false; int pc = -1;
                            try { playing = ps.isPlaying; } catch { }
                            try { pc = ps.particleCount; } catch { }
                            if (pc <= 0 && !playing) continue;
                            string suf = path;
                            int bi = suf.IndexOf("BlockCrystal(Clone)");
                            if (bi >= 0) suf = "BC/" + suf.Substring(bi + "BlockCrystal(Clone)/".Length);
                            else
                            {
                                bi = suf.IndexOf("BlockOrb(Clone)");
                                if (bi >= 0) suf = "BO/" + suf.Substring(bi + "BlockOrb(Clone)/".Length);
                                else continue;
                            }
                            if (!seenSuf.Add(suf)) continue;
                            string mat = "null", mtex = "null", mcol = "";
                            try
                            {
                                var pr = ps.GetComponent<UnityEngine.ParticleSystemRenderer>();
                                if (pr != null && pr.Pointer != IntPtr.Zero)
                                {
                                    var m = pr.sharedMaterial;
                                    if (m != null && m.Pointer != IntPtr.Zero)
                                    {
                                        mat = m.name + "/" + (m.shader != null ? m.shader.name : "?");
                                        try { var mt = m.mainTexture; if (mt != null && mt.Pointer != IntPtr.Zero) mtex = mt.name + ":" + mt.width + "x" + mt.height; } catch { }
                                        try { var mc = m.color; mcol = " matcol=" + mc.r.ToString("0.00") + "," + mc.g.ToString("0.00") + "," + mc.b.ToString("0.00") + "," + mc.a.ToString("0.00"); } catch { }
                                    }
                                    mcol += " enabled=" + pr.enabled + " layer=" + pr.sortingLayerName + " ord=" + pr.sortingOrder;
                                }
                            }
                            catch { }
                            string pcol = "";
                            try
                            {
                                var mm = ps.main;
                                var sc = mm.startColor;
                                Color c = sc.color;
                                pcol = " startCol=" + c.r.ToString("0.00") + "," + c.g.ToString("0.00") + "," + c.b.ToString("0.00") + "," + c.a.ToString("0.00") + " max=" + mm.maxParticles + " size=" + mm.startSizeMultiplier.ToString("0.00") + " spd=" + mm.startSpeedMultiplier.ToString("0.00") + " life=" + mm.startLifetimeMultiplier.ToString("0.00");
                            }
                            catch (Exception ce) { pcol = " pcolErr=" + ce.Message; }
                            L("DIAGPS[" + shown + "] " + suf + " cnt=" + pc + " mat=" + mat + " tex=" + mtex + mcol + pcol);
                            shown++;
                        }
                        L("DIAGPS shown=" + shown);
                    }
                }
                catch (Exception pe) { L("DIAGPS exc " + pe.GetType().Name + " " + pe.Message); }
            }
            catch (Exception e) { L("DiagNotes exc " + e.GetType().Name + " " + e.Message); }
        }

        public static void Dump()
        {
            try
            {
                var cam = Camera.main;
                if (cam != null)
                {
                    var cp = cam.transform.position; var ce = cam.transform.eulerAngles;
                    L("CAM name=" + cam.name + " ortho=" + cam.orthographic + " orthoSize=" + cam.orthographicSize + " fov=" + cam.fieldOfView + " pos=" + cp.x.ToString("0.00") + "," + cp.y.ToString("0.00") + "," + cp.z.ToString("0.00") + " rot=" + ce.x.ToString("0.0") + "," + ce.y.ToString("0.0") + "," + ce.z.ToString("0.0") + " near=" + cam.nearClipPlane + " far=" + cam.farClipPlane + " clear=" + cam.clearFlags + " bg=" + cam.backgroundColor.r.ToString("0.0") + "," + cam.backgroundColor.g.ToString("0.0") + "," + cam.backgroundColor.b.ToString("0.0") + " mask=" + cam.cullingMask);
                }
                else L("CAM main=null");
                var cams = Camera.allCameras;
                if (cams != null)
                {
                    for (int i = 0; i < cams.Length; i++) { var c = cams[i]; if (c != null) L("cam[" + i + "] " + c.name + " depth=" + c.depth + " ortho=" + c.orthographic + " active=" + c.gameObject.activeInHierarchy); }
                }
                var o = UnityEngine.Object.FindObjectOfType(Il2CppInterop.Runtime.Il2CppType.Of<StageDecoController>());
                if (o == null || o.Pointer == IntPtr.Zero) { L("StageDecoController null"); return; }
                var ctl = o.TryCast<StageDecoController>();
                if (ctl == null) { L("ctl cast null"); return; }
                int segN = -1; try { segN = ctl.themeSegments != null ? ctl.themeSegments.Count : -1; } catch { }
                L("CTL " + ctl.name + " path=" + PathOf(ctl.transform) + " segN=" + segN + " curIdx=" + ctl.currentThemeSegmentIndex);
                try
                {
                    var segs = ctl.themeSegments;
                    if (segs != null)
                    {
                        for (int i = 0; i < segs.Count; i++)
                        {
                            var s = segs[i];
                            if (s == null) continue;
                            L("SEG[" + i + "] t=" + s.StartTime.ToString("0.0") + "~" + s.EndTime.ToString("0.0") + " type=" + s.ThemeType + " instance=" + (s.ThemeInstance != null ? s.ThemeInstance.name : "null"));
                        }
                    }
                }
                catch (Exception se) { L("segs exc " + se.Message); }
                var ts = ctl.activeThemeSegment;
                if (ts == null) { L("activeThemeSegment null"); return; }
                var th = ts.ThemeInstance;
                if (th == null) { L("ThemeInstance null"); return; }
                L("THEME " + th.name + " path=" + PathOf(th.transform));
                var bg = th.background;
                if (bg != null && bg.Pointer != IntPtr.Zero)
                {
                    L("background=" + bg.name + " desc=" + bg.description + " path=" + PathOf(bg.transform));
                    DumpTransform(bg.transform, 0, 5);
                }
                else L("theme.background null");
                try
                {
                    var fb = ctl.ffThemeBackground;
                    if (fb != null && fb.Pointer != IntPtr.Zero) L("ctl.ffThemeBackground=" + fb.name + " path=" + PathOf(fb.transform) + " desc=" + fb.description);
                }
                catch { }
                try
                {
                    var ss = th.spriteShape;
                    if (ss != null && ss.Pointer != IntPtr.Zero) { L("spriteShape=" + ss.name + " path=" + PathOf(ss.transform)); DumpTransform(ss.transform, 0, 2); }
                    // 地形 SpriteShape 诊断
                    try
                    {
                        var ssc = ss != null ? ss.spriteShapeController : null;
                        UnityEngine.U2D.SpriteShape ssa = null;
                        try { ssa = ss != null ? ss.spriteShape : null; } catch (Exception sae) { L("read ss.spriteShape exc " + sae.Message); }
                        if (ssc != null && ssc.Pointer != IntPtr.Zero) L("SSCTL " + ssc.name + " path=" + PathOf(ssc.transform) + " actSelf=" + ssc.gameObject.activeSelf + " actHier=" + ssc.gameObject.activeInHierarchy);
                        else L("SSCTL null (spriteShapeController)");
                        if (ssa != null && ssa.Pointer != IntPtr.Zero)
                        {
                            string ft = "null"; try { var ftex = ssa.fillTexture; if (ftex != null) ft = ftex.name + " " + ftex.width + "x" + ftex.height + " readable=" + ftex.isReadable; } catch (Exception fe) { ft = "ERR " + fe.Message; }
                            int arN = -1; try { arN = ssa.angleRanges != null ? ssa.angleRanges.Count : -1; } catch { }
                            int csN = -1; try { csN = ssa.cornerSprites != null ? ssa.cornerSprites.Count : -1; } catch { }
                            L("SSASSET name=" + ssa.name + " fillTex=" + ft + " fillOffset=" + ssa.fillOffset.ToString("0.00") + " borders=" + ssa.useSpriteBorders + " angleRanges=" + arN + " cornerSprites=" + csN);
                            try
                            {
                                var ars = ssa.angleRanges;
                                for (int ai = 0; ars != null && ai < ars.Count; ai++)
                                {
                                    var ar = ars[ai];
                                    string sps = "";
                                    try { if (ar.sprites != null) for (int si = 0; si < ar.sprites.Count; si++) { var sp1 = ar.sprites[si]; if (sp1 != null) sps += (sp1.name + "[" + sp1.rect.width.ToString("0") + "x" + sp1.rect.height.ToString("0") + " tex=" + (sp1.texture != null ? sp1.texture.name + ":" + sp1.texture.width + "x" + sp1.texture.height + (sp1.texture.isReadable ? ":R" : "") : "null") + "] "); } } catch (Exception e1) { sps = "ERR " + e1.Message; }
                                    L("  ANGLE[" + ai + "] start=" + ar.start.ToString("0") + " end=" + ar.end.ToString("0") + " order=" + ar.order + " sprites=" + sps);
                                }
                            }
                            catch (Exception ae2) { L("angleRanges exc " + ae2.Message); }
                            try
                            {
                                var css = ssa.cornerSprites;
                                for (int ci2 = 0; css != null && ci2 < css.Count; ci2++)
                                {
                                    var cs = css[ci2]; string csp = "";
                                    try { if (cs.sprites != null) for (int si = 0; si < cs.sprites.Count; si++) { var sp1 = cs.sprites[si]; if (sp1 != null) csp += (sp1.name + "[" + sp1.rect.width.ToString("0") + "x" + sp1.rect.height.ToString("0") + "] "); } } catch (Exception e2) { csp = "ERR " + e2.Message; }
                                    L("  CORNER[" + ci2 + "] type=" + cs.cornerType + " sprites=" + csp);
                                }
                            }
                            catch (Exception ce2) { L("cornerSprites exc " + ce2.Message); }
                        }
                        else L("spriteShape asset null");
                        try
                        {
                            var allR = UnityEngine.Object.FindObjectsOfType(Il2CppInterop.Runtime.Il2CppType.Of<UnityEngine.U2D.SpriteShapeRenderer>(), true);
                            L("SceneSpriteShapeRenderers=" + (allR == null ? -1 : allR.Length));
                            if (allR != null) for (int ri = 0; ri < allR.Length; ri++)
                            {
                                var r1 = allR[ri].TryCast<UnityEngine.U2D.SpriteShapeRenderer>();
                                if (r1 != null) L("  SSR[" + ri + "] path=" + PathOf(r1.transform) + " actHier=" + r1.gameObject.activeInHierarchy + " color=" + r1.color.r.ToString("0.00") + "," + r1.color.g.ToString("0.00") + "," + r1.color.b.ToString("0.00") + "," + r1.color.a.ToString("0.00") + " layer=" + r1.sortingLayerName + " order=" + r1.sortingOrder);
                                if (ri == 0 && r1 != null)
                                {
                                    try { var m0 = r1.sharedMaterial; L("  SSR0 mat=" + (m0 != null ? m0.name : "null") + " shader=" + (m0 != null && m0.shader != null ? m0.shader.name : "?") + " tex=" + (m0 != null && m0.mainTexture != null ? m0.mainTexture.name + " " + m0.mainTexture.width + "x" + m0.mainTexture.height : "null")); } catch (Exception me0) { L("  SSR0 mat exc " + me0.Message); }
                                    try { var comps = r1.gameObject.GetComponents<UnityEngine.Component>(); string cn = ""; for (int ci = 0; comps != null && ci < comps.Length; ci++) { if (comps[ci] != null) cn += ProbeUtil.NativeClassName(comps[ci]) + ","; } L("  SSR0 GO-components=" + cn); } catch (Exception ce0) { L("  SSR0 comps exc " + ce0.Message); }
                                }
                            }
                        }
                        catch (Exception re2) { L("find SSR exc " + re2.Message); }
                    }
                    catch (Exception sse) { L("SS diag exc " + sse.Message); }
                }
                catch { }
                // 场景根对象（看整体层级）
                try
                {
                    var scn = UnityEngine.SceneManagement.SceneManager.GetActiveScene();
                    var roots = scn.GetRootGameObjects();
                    for (int i = 0; roots != null && i < roots.Length; i++) L("ROOT[" + i + "] " + (roots[i] != null ? roots[i].name + " act=" + roots[i].activeSelf : "null"));
                }
                catch (Exception re) { L("roots exc " + re.Message); }
            }
            catch (Exception e) { L("dump exc " + e.GetType().Name + " " + e.Message); }
        }

        static string PathOf(Transform t)
        {
            try
            {
                string s = t.name; int d = 0;
                while (t.parent != null && d < 8) { t = t.parent; s = t.name + "/" + s; d++; }
                return s;
            }
            catch { return "?"; }
        }

        static void DumpTransform(Transform t, int depth, int maxDepth)
        {
            if (t == null || depth > maxDepth) return;
            string line = new string(' ', depth * 2) + t.name;
            try
            {
                var go = t.gameObject;
                line += " act=" + go.activeSelf;
                var p = t.position; line += " pos=" + p.x.ToString("0.0") + "," + p.y.ToString("0.0") + "," + p.z.ToString("0.0");
                line += " ch=" + t.childCount;
                var sr = go.GetComponent<SpriteRenderer>();
                if (sr != null && sr.Pointer != IntPtr.Zero)
                {
                    var sp = sr.sprite;
                    float bw = 0f, bh = 0f; string sn = "null";
                    if (sp != null && sp.Pointer != IntPtr.Zero) { sn = sp.name; var b = sp.bounds.size; bw = b.x; bh = b.y; }
                    line += " SR[sprite=" + sn + " layer=" + sr.sortingLayerName + "(" + sr.sortingLayerID + ") order=" + sr.sortingOrder + " size=" + bw.ToString("0.0") + "x" + bh.ToString("0.0") + " color=" + sr.color.r.ToString("0.0") + "," + sr.color.g.ToString("0.0") + "," + sr.color.b.ToString("0.0") + " a=" + sr.color.a.ToString("0.0") + " flipX=" + sr.flipX + " en=" + sr.enabled + "]";
                }
            }
            catch (Exception e) { line += " ERR:" + e.Message; }
            L(line);
            for (int i = 0; i < t.childCount; i++) { try { DumpTransform(t.GetChild(i), depth + 1, maxDepth); } catch { } }
        }
    }
}


