using Unity.Profiling;
using UnityEngine;

namespace Yomawari
{
    /**
     * <summary>
     * 1 秒ごとに heartbeat を出す。メインスレッドが止まる（ハング）と途絶えるので、ハーネスはそれで検出する。
     * パフォーマンスの判定のため、その 1 秒でいちばん長かったフレームの時間（frame_max、ms）と、Unity 標準の
     * ProfilerRecorder で読めるメモリ（mem_total: Total Used Memory、mem_gfx: Gfx Used Memory。読めなければ出さない）も付ける。
     * メモリが増え続けるとき、何が増えたかを見るため、種類ごとのメモリと数（Breakdown。テクスチャ・メッシュ・マテリアル・
     * 音声・アセット・オブジェクトなど）も、読めるときだけ付ける。音声以外は development build でだけ読める。
     * 音量の設定が実際の音に効いているかを見るため、その 1 秒の最終出力（AudioListener.GetOutputData）の大きさ（audio_db、
     * 実効値の dBFS。無音は -100）も付ける。
     * 解像度か画面モードが変わったときは resolution も出す。
     * YomawariLog が -yomawari のときだけ生成する
     * </summary>
     */
    public class YomawariHeartbeat : MonoBehaviour
    {
        const float Interval = 1f;
        const float SilentDb = -100f;

        float elapsed;
        float frameMax;
        int frames;
        ProfilerRecorder totalMem;
        ProfilerRecorder gfxMem;

        // （heartbeat の名前, ProfilerRecorder のカウンター名）
        static readonly string[,] Breakdown =
        {
            { "mem_tex", "Texture Memory" }, { "n_tex", "Texture Count" },
            { "mem_mesh", "Mesh Memory" }, { "n_mesh", "Mesh Count" },
            { "mem_mat", "Material Memory" }, { "n_mat", "Material Count" },
            { "mem_audio", "Audio Used Memory" },
            { "n_asset", "Asset Count" }, { "n_go", "Game Object Count" }, { "n_obj", "Object Count" },
        };
        readonly ProfilerRecorder[] breakdown = new ProfilerRecorder[Breakdown.GetLength(0)];
        int lastWidth = -1;
        int lastHeight = -1;
        FullScreenMode lastMode;
        readonly float[] samples = new float[256]; // GetOutputData は 2 のべき乗の長さ（64〜8192）
        double sumSquares;
        int sampleCount;

        void OnEnable()
        {
            totalMem = ProfilerRecorder.StartNew(ProfilerCategory.Memory, "Total Used Memory");
            gfxMem = ProfilerRecorder.StartNew(ProfilerCategory.Memory, "Gfx Used Memory");
            for (var i = 0; i < breakdown.Length; i++)
                breakdown[i] = ProfilerRecorder.StartNew(ProfilerCategory.Memory, Breakdown[i, 1]);
        }

        void OnDisable()
        {
            totalMem.Dispose();
            gfxMem.Dispose();
            for (var i = 0; i < breakdown.Length; i++) breakdown[i].Dispose();
        }

        void Update()
        {
            EmitResolutionIfChanged();

            // timeScale の影響を受けないよう unscaledDeltaTime で数える
            var dt = Time.unscaledDeltaTime;
            elapsed += dt;
            if (dt > frameMax) frameMax = dt;
            frames++;
            AudioListener.GetOutputData(samples, 0);
            foreach (var x in samples) sumSquares += x * x;
            sampleCount += samples.Length;
            if (elapsed < Interval) return;

            var fps = frames / elapsed;
            var fields = "\"fps\":" + YomawariFormat.Num(fps) +
                         ",\"frame_max\":" + YomawariFormat.Num(frameMax * 1000f) +
                         ",\"gc_mem\":" + System.GC.GetTotalMemory(false);
            if (totalMem.Valid) fields += ",\"mem_total\":" + totalMem.LastValue;
            if (gfxMem.Valid) fields += ",\"mem_gfx\":" + gfxMem.LastValue;
            for (var i = 0; i < breakdown.Length; i++)
                if (breakdown[i].Valid) fields += ",\"" + Breakdown[i, 0] + "\":" + breakdown[i].LastValue;
            if (sampleCount > 0)
            {
                var rms = System.Math.Sqrt(sumSquares / sampleCount);
                var db = rms > 1e-5 ? (float)(20 * System.Math.Log10(rms)) : SilentDb;
                fields += ",\"audio_db\":" + YomawariFormat.Num(db);
            }
            sumSquares = 0;
            sampleCount = 0;
            YomawariLog.Emit("heartbeat", fields);
            elapsed = 0f;
            frameMax = 0f;
            frames = 0;
        }

        // 描画領域のピクセル数と画面モードを、最初と変わったときだけ出す。
        // ハーネスはウィンドウの外枠（タイトルバー込み）とこの値から、描画領域の位置と Retina の倍率を求める
        void EmitResolutionIfChanged()
        {
            int w = Screen.width, h = Screen.height;
            var mode = Screen.fullScreenMode;
            if (w == lastWidth && h == lastHeight && mode == lastMode) return;
            lastWidth = w;
            lastHeight = h;
            lastMode = mode;
            YomawariLog.Emit("resolution",
                "\"w\":" + YomawariFormat.Num(w) +
                ",\"h\":" + YomawariFormat.Num(h) +
                ",\"mode\":" + YomawariFormat.Str(mode.ToString()));
        }
    }
}
