import { useEffect, useRef } from "react";
import "./CodeTrail.css";

const SYMBOLS = ["{", "}", "<", ">", "/", "*", ";", "(", ")", "=", "</>", "{}", "=>"];
const MIN_GAP = 14;     // px the mouse must move before the next symbol
const LIFE_MS = 900;    // matches the CSS animation
const MAX_ALIVE = 45;   // never more symbols than this on screen

// Glowing code symbols that drift away from the cursor.
// Off on touch screens and when the OS asks for reduced motion.
export default function CodeTrail() {
  const layerRef = useRef(null);

  useEffect(() => {
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const finePointer = window.matchMedia("(pointer: fine)").matches;
    if (reduceMotion || !finePointer) return;

    const layer = layerRef.current;
    let lastX = null;
    let lastY = null;
    let alive = 0;

    function onMove(e) {
      if (lastX !== null && Math.hypot(e.clientX - lastX, e.clientY - lastY) < MIN_GAP) return;
      lastX = e.clientX;
      lastY = e.clientY;
      if (alive >= MAX_ALIVE) return;

      const symbol = document.createElement("span");
      symbol.className = "code-trail-symbol";
      symbol.textContent = SYMBOLS[Math.floor(Math.random() * SYMBOLS.length)];
      symbol.style.left = `${e.clientX}px`;
      symbol.style.top = `${e.clientY}px`;
      symbol.style.fontSize = `${11 + Math.random() * 7}px`;
      symbol.style.setProperty("--dx", `${(Math.random() - 0.5) * 50}px`);
      symbol.style.setProperty("--dy", `${-(14 + Math.random() * 30)}px`);
      symbol.style.setProperty("--rot", `${(Math.random() - 0.5) * 60}deg`);
      layer.appendChild(symbol);
      alive += 1;
      setTimeout(() => {
        symbol.remove();
        alive -= 1;
      }, LIFE_MS);
    }

    function onLeave() {
      lastX = null;
      lastY = null;
    }

    window.addEventListener("mousemove", onMove, { passive: true });
    document.addEventListener("mouseleave", onLeave);
    return () => {
      window.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseleave", onLeave);
      layer.replaceChildren();
    };
  }, []);

  return <div className="code-trail" ref={layerRef} aria-hidden="true" />;
}