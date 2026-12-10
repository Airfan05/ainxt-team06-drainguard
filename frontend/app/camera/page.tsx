"use client";

import { useEffect, useRef, useState } from "react";

const API = process.env.NEXT_PUBLIC_API ?? "";

const FPS = 4;
const QUALITY = 0.7;

export default function CameraPage() {
  const video = useRef<HTMLVideoElement | null>(null);
  const canvas = useRef<HTMLCanvasElement | null>(null);

  const [key, setKey] = useState("");
  const [asset, setAsset] = useState("PUMP-01");
  const [state, setState] = useState("starting camera");
  const [sent, setSent] = useState(0);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let stream: MediaStream | null = null;

    (async () => {
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          video: { width: 1280, height: 720 }
        });
        if (video.current) {
          video.current.srcObject = stream;
          await video.current.play();
        }
        setState("camera ready");
      } catch {
        setState("camera blocked");
        setError("The browser refused camera access on this page.");
      }
    })();

    return () => {
      stream?.getTracks().forEach(track => track.stop());
    };
  }, []);

  useEffect(() => {
    if (!key || state !== "camera ready") return;

    let cancelled = false;

    const timer = window.setInterval(async () => {
      const media = video.current;
      const surface = canvas.current;

      if (!media || !surface || !media.videoWidth || cancelled) return;

      surface.width = media.videoWidth;
      surface.height = media.videoHeight;

      const context = surface.getContext("2d");
      if (!context) return;

      context.drawImage(media, 0, 0, surface.width, surface.height);

      const blob = await new Promise<Blob | null>(resolve =>
        surface.toBlob(resolve, "image/jpeg", QUALITY)
      );

      if (!blob || cancelled) return;

      const encoded = await new Promise<string>(resolve => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.readAsDataURL(blob);
      });

      try {
        const response = await fetch(`${API}/api/v1/camera/frame`, {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            key,
            asset_id: asset,
            captured_at: new Date().toISOString(),
            jpeg_b64: encoded.split(",", 2)[1]
          })
        });

        if (!response.ok) {
          const body = await response.json().catch(() => null);
          setError(String(body?.detail ?? `Frame ${response.status}`));
          return;
        }

        setError(null);
        setSent(count => count + 1);
      } catch (failure) {
        setError(
          failure instanceof Error ? failure.message : String(failure)
        );
      }
    }, Math.round(1000 / FPS));

    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [key, asset, state]);

  return (
    <main className="camera-page">
      <h1>Site camera</h1>

      <p className="camera-note">
        This page turns this device into the site camera. The key stays in
        memory and is never stored. Frames go to the dashboard and are not
        recorded.
      </p>

      <label htmlFor="camera-key">Camera key</label>
      <input
        id="camera-key"
        type="password"
        value={key}
        onChange={event => setKey(event.target.value)}
        autoComplete="off"
      />

      <label htmlFor="camera-asset">Asset</label>
      <select
        id="camera-asset"
        value={asset}
        onChange={event => setAsset(event.target.value)}
      >
        <option value="PUMP-01">PUMP-01</option>
        <option value="PUMP-02">PUMP-02</option>
        <option value="PUMP-03">PUMP-03</option>
      </select>

      <video ref={video} muted playsInline className="camera-preview" />
      <canvas ref={canvas} hidden />

      <p data-state={state}>{state}</p>
      <p>{sent} frames sent</p>
      {error && <p role="alert">{error}</p>}
    </main>
  );
}
