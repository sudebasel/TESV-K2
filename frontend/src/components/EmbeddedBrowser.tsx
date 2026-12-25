import { useRef } from "react";
import { Maximize } from "lucide-react";

/** Paylaşımlı tarayıcı (noVNC): giriş adımında ve yönlendirmeli belgelerde aynı oturum gösterilir. */
export function EmbeddedBrowser({ novncUrl }: { novncUrl: string }) {
  const box = useRef<HTMLDivElement>(null);
  return (
    <div ref={box} className="relative bg-slate-900">
      <iframe
        title="Gömülü tarayıcı"
        src={`${novncUrl}/vnc.html?autoconnect=1&resize=scale&reconnect=1&show_dot=1`}
        className="h-[60vh] min-h-[320px] w-full sm:h-[640px] [:fullscreen>&]:h-screen"
      />
      <button
        type="button"
        onClick={() => (document.fullscreenElement ? document.exitFullscreen() : box.current?.requestFullscreen())}
        className="absolute bottom-3 right-3 flex items-center gap-1.5 rounded-lg bg-white/95 px-3 py-2 text-sm font-semibold text-slate-800 shadow hover:bg-white"
      >
        <Maximize size={16} /> Tam ekran
      </button>
    </div>
  );
}
