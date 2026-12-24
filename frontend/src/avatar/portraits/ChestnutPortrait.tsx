import type { AvatarCommand } from "../../api/client";
import type { CharacterPortraitProps } from "./YingPortrait";

function parseNum(value: string): number {
  const parsed = Number.parseFloat(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function renderCatMouth(emotion: AvatarCommand["emotion"], jaw: number, widthScale: number, uid: string) {
  const cx = 210;
  const cy = 248;
  if (jaw >= 0.09) {
    const hw = (emotion === "surprised" ? 10 : 14) * widthScale * (0.85 + jaw * 0.22);
    const openH = Math.max(5.5, jaw * (emotion === "surprised" ? 22 : 19));
    const topY = cy - 1;
    const botY = cy + openH;
    return (
      <g className="portrait-mouth">
        <path
          d={`M ${cx - hw} ${topY} Q ${cx - hw * 0.45} ${topY + 4.2} ${cx} ${topY - 1.5} Q ${cx + hw * 0.45} ${topY + 4.2} ${cx + hw} ${topY} Q ${cx + hw * 0.65} ${botY} ${cx} ${botY} Q ${cx - hw * 0.65} ${botY} ${cx - hw} ${topY} Z`}
          fill={`url(#${uid}-mouth-cav)`}
          stroke="#5f3224"
          strokeWidth="1.7"
          strokeLinejoin="round"
        />
        {openH > 8 && (
          <ellipse cx={cx} cy={botY - openH * 0.26} rx={hw * 0.56} ry={Math.max(2.6, openH * 0.3)} fill="#eb8288" />
        )}
        {openH > 9 && (
          <g fill="#fffbf5">
            <polygon points={`${cx - hw * 0.62},${topY + 1.5} ${cx - hw * 0.42},${topY + 2.2} ${cx - hw * 0.5},${topY + 6}`} />
            <polygon points={`${cx + hw * 0.62},${topY + 1.5} ${cx + hw * 0.42},${topY + 2.2} ${cx + hw * 0.5},${topY + 6}`} />
          </g>
        )}
      </g>
    );
  }

  let line = `M ${cx - 15} ${cy + 1} Q ${cx - 7.5} ${cy + 8.5} ${cx} ${cy + 0.5} Q ${cx + 7.5} ${cy + 8.5} ${cx + 15} ${cy + 1}`;
  if (emotion === "happy") line = `M ${cx - 17} ${cy - 1} Q ${cx - 8} ${cy + 10.5} ${cx} ${cy} Q ${cx + 8} ${cy + 10.5} ${cx + 17} ${cy - 1}`;
  else if (emotion === "amused") line = `M ${cx - 14} ${cy + 2} Q ${cx - 6} ${cy + 8.5} ${cx} ${cy + 1} Q ${cx + 8} ${cy + 9} ${cx + 17.5} ${cy - 2.5}`;
  else if (emotion === "surprised") line = `M ${cx - 6} ${cy + 2} Q ${cx} ${cy + 9.5} ${cx + 6} ${cy + 2} Q ${cx} ${cy - 3} ${cx - 6} ${cy + 2} Z`;
  else if (emotion === "thinking") line = `M ${cx - 11} ${cy + 3.5} Q ${cx - 2} ${cy + 5.5} ${cx + 4} ${cy + 1.5} Q ${cx + 10} ${cy + 4} ${cx + 13} ${cy + 1}`;
  else if (emotion === "touched") line = `M ${cx - 13} ${cy + 2} Q ${cx - 6} ${cy + 8} ${cx} ${cy + 1.5} Q ${cx + 6} ${cy + 8} ${cx + 13} ${cy + 2}`;
  else if (emotion === "annoyed") line = `M ${cx - 13} ${cy + 5.5} Q ${cx} ${cy - 2.2} ${cx + 13} ${cy + 5.5}`;
  else if (emotion === "sleepy") line = `M ${cx - 10} ${cy + 3} Q ${cx - 5} ${cy + 6.2} ${cx} ${cy + 2.2} Q ${cx + 5} ${cy + 6.2} ${cx + 10} ${cy + 3}`;

  return (
    <g className="portrait-mouth">
      <path d={`M ${cx} ${cy - 8.5} L ${cx} ${cy + 0.8}`} stroke="#6e3e2d" strokeWidth="1.65" strokeLinecap="round" />
      <path d={line} fill={emotion === "surprised" ? "#8b3d40" : "none"} stroke="#6e3e2d" strokeWidth="2.0" strokeLinecap="round" strokeLinejoin="round" />
    </g>
  );
}

export function ChestnutPortrait({ uid, command, pose, compact = false }: CharacterPortraitProps) {
  const lookX = parseNum(pose["--look-x"]);
  const lookY = parseNum(pose["--look-y"]);
  const headX = parseNum(pose["--head-x"]);
  const headY = parseNum(pose["--head-y"]);
  const headRot = parseNum(pose["--head-rot"]);
  const bodyY = parseNum(pose["--body-y"]);
  const earTilt = parseNum(pose["--ear-tilt"]);
  const browY = parseNum(pose["--brow-y"]);
  const leftBrowRot = parseNum(pose["--left-brow-rot"]);
  const rightBrowRot = parseNum(pose["--right-brow-rot"]);
  const leftLid = pose["--left-lid"];
  const rightLid = pose["--right-lid"];
  const jaw = pose["--jaw"];
  const blush = pose["--blush"];
  const sparkle = pose["--sparkle"];
  const smilingClosed = command.emotion === "happy" || command.emotion === "amused";
  const annoyed = command.emotion === "annoyed";

  const renderCatEye = (side: "left" | "right", cx: number, lid: number) => {
    const dir = side === "left" ? -1 : 1;
    const clipId = `${uid}-eye-${side}`;
    const openRatio = Math.max(0.06, Math.min(1.12, lid));
    const closed = openRatio < 0.28;
    const clipH = 34 * openRatio;
    const cy = 208;
    const ix = cx + lookX * 0.72;
    const iy = cy + lookY * 0.56;
    const pupilRx = command.emotion === "surprised" || command.emotion === "touched" ? 6.8 : 5.2;
    return (
      <g key={side} className={`portrait-eye portrait-eye-${side}`}>
        <defs>
          <clipPath id={clipId}>
            <ellipse cx={cx} cy={cy} rx="21" ry={Math.max(2, clipH * 0.52)} />
          </clipPath>
        </defs>
        {closed ? (
          <path
            d={smilingClosed
              ? `M ${cx - 19} ${cy + 2} Q ${cx} ${cy - 14} ${cx + 19} ${cy + 2}`
              : `M ${cx - 18} ${cy} Q ${cx} ${cy + 9} ${cx + 18} ${cy}`}
            fill="none"
            stroke="#412419"
            strokeWidth="3.6"
            strokeLinecap="round"
          />
        ) : (
          <g>
            <g clipPath={`url(#${clipId})`}>
              <ellipse cx={cx} cy={cy} rx="20.5" ry="18.2" fill="#fffaf2" />
              <g transform={`translate(${ix - cx} ${iy - cy})`}>
                <ellipse cx={cx} cy={cy} rx="16.4" ry="16.6" fill="#2c4625" />
                <ellipse cx={cx} cy={cy + 0.5} rx="14.8" ry="15" fill={`url(#${uid}-iris)`} />
                <path d={`M ${cx - 11.5} ${cy + 4} Q ${cx} ${cy + 15.5} ${cx + 11.5} ${cy + 4} Q ${cx} ${cy + 11.2} ${cx - 11.5} ${cy + 4} Z`} fill="#f4eb95" opacity="0.86" />
                <ellipse cx={cx} cy={cy + 0.4} rx={pupilRx} ry="10.2" fill="#1c2219" />
                <path d={`M ${cx - 14} ${cy - 10} Q ${cx} ${cy - 3} ${cx + 14} ${cy - 10} L ${cx + 14} ${cy - 16} L ${cx - 14} ${cy - 16} Z`} fill="#243a20" opacity="0.48" />
                <ellipse cx={cx - 5.8} cy={cy - 6.4} rx="4.6" ry="3.8" fill="#ffffff" opacity="0.97" />
                <circle cx={cx + 6.2} cy={cy + 6.2} r="2.3" fill="#fffbe6" opacity="0.92" />
                {sparkle > 0.5 && (
                  <path
                    d={`M ${cx + 5.8} ${cy - 9.2} L ${cx + 7} ${cy - 6.2} L ${cx + 10} ${cy - 5} L ${cx + 7} ${cy - 3.8} L ${cx + 5.8} ${cy - 0.8} L ${cx + 4.6} ${cy - 3.8} L ${cx + 1.6} ${cy - 5} L ${cx + 4.6} ${cy - 6.2} Z`}
                    fill="#fffbe0"
                    opacity={Math.min(0.95, sparkle)}
                  />
                )}
              </g>
              {annoyed && (
                <path
                  d={side === "left"
                    ? `M ${cx - 22} ${cy - 16} L ${cx + 22} ${cy - 6} L ${cx + 22} ${cy - 22} L ${cx - 22} ${cy - 22} Z`
                    : `M ${cx - 22} ${cy - 6} L ${cx + 22} ${cy - 16} L ${cx + 22} ${cy - 22} L ${cx - 22} ${cy - 22} Z`}
                  fill="#e69148"
                />
              )}
            </g>
            <path
              d={`M ${cx - 20.5} ${cy - 2.5} Q ${cx - dir * 2} ${cy - 19 + (1 - openRatio) * 11} ${cx + 20.5} ${cy - 2.5}`}
              fill="none"
              stroke="#3b2016"
              strokeWidth="3.8"
              strokeLinecap="round"
            />
            <path
              d={`M ${cx - 12} ${cy + 16.5} Q ${cx} ${cy + 18.8} ${cx + 12} ${cy + 16.5}`}
              fill="none"
              stroke="#9a674a"
              strokeWidth="1.25"
              strokeLinecap="round"
              opacity="0.65"
            />
          </g>
        )}
      </g>
    );
  };

  return (
    <svg
      className="portrait-svg portrait-chestnut"
      viewBox={compact ? "60 54 300 300" : "0 0 420 460"}
      preserveAspectRatio="xMidYMax meet"
      aria-hidden="true"
    >
      <defs>
        <radialGradient id={`${uid}-bg-glow`} cx="50%" cy="46%" r="56%">
          <stop offset="0%" stopColor="#f0b66c" stopOpacity="0.26" />
          <stop offset="56%" stopColor="#b06934" stopOpacity="0.1" />
          <stop offset="100%" stopColor="#1b1a18" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={`${uid}-fur-orange`} x1="20%" y1="6%" x2="82%" y2="95%">
          <stop offset="0%" stopColor="#f4aa5a" />
          <stop offset="48%" stopColor="#df873b" />
          <stop offset="100%" stopColor="#b96223" />
        </linearGradient>
        <linearGradient id={`${uid}-fur-stripe`} x1="0%" y1="0%" x2="0%" y2="100%">
          <stop offset="0%" stopColor="#b75b1d" />
          <stop offset="100%" stopColor="#8f4013" />
        </linearGradient>
        <linearGradient id={`${uid}-fur-cream`} x1="28%" y1="5%" x2="72%" y2="95%">
          <stop offset="0%" stopColor="#fffaf2" />
          <stop offset="68%" stopColor="#f4e6d2" />
          <stop offset="100%" stopColor="#e2ccb2" />
        </linearGradient>
        <linearGradient id={`${uid}-ear-inner`} x1="50%" y1="0%" x2="50%" y2="100%">
          <stop offset="0%" stopColor="#f3a89e" />
          <stop offset="100%" stopColor="#f9d4c6" />
        </linearGradient>
        <linearGradient id={`${uid}-iris`} x1="50%" y1="0%" x2="50%" y2="100%">
          <stop offset="0%" stopColor="#2f562b" />
          <stop offset="38%" stopColor="#5b9647" />
          <stop offset="76%" stopColor="#a7cd5a" />
          <stop offset="100%" stopColor="#e9e286" />
        </linearGradient>
        <linearGradient id={`${uid}-scarf`} x1="15%" y1="0%" x2="85%" y2="100%">
          <stop offset="0%" stopColor="#8b3b3a" />
          <stop offset="55%" stopColor="#652829" />
          <stop offset="100%" stopColor="#431a1c" />
        </linearGradient>
        <linearGradient id={`${uid}-bell`} x1="20%" y1="10%" x2="80%" y2="90%">
          <stop offset="0%" stopColor="#ffebb3" />
          <stop offset="55%" stopColor="#dfa952" />
          <stop offset="100%" stopColor="#996827" />
        </linearGradient>
        <radialGradient id={`${uid}-blush`} cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#f18b82" stopOpacity="0.65" />
          <stop offset="100%" stopColor="#f18b82" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={`${uid}-mouth-cav`} x1="50%" y1="0%" x2="50%" y2="100%">
          <stop offset="0%" stopColor="#722b2d" />
          <stop offset="100%" stopColor="#ad4a4d" />
        </linearGradient>
      </defs>

      {!compact && (
        <g className="portrait-atmosphere">
          <ellipse cx="210" cy="232" rx="182" ry="184" fill={`url(#${uid}-bg-glow)`} />
          <circle cx="84" cy="146" r="2.2" fill="#f7cb82" opacity="0.45" />
          <circle cx="338" cy="126" r="1.8" fill="#f7cb82" opacity="0.4" />
        </g>
      )}

      <g className="portrait-body-rig" transform={`translate(0 ${bodyY})`}>
        {/* Fluffy swaying tabby tail behind right flank */}
        <g className="portrait-tail-rig">
          <path
            d="M 282 406 C 328 394 362 356 364 304 C 366 268 352 246 336 244 C 320 242 313 259 318 278 C 323 298 318 338 286 364 Z"
            fill={`url(#${uid}-fur-orange)`}
            stroke="#733918"
            strokeWidth="1.6"
          />
          {/* Cream tail tip */}
          <path
            d="M 336 244 C 322 243 314 256 318 275 C 328 272 341 273 354 282 C 361 262 351 246 336 244 Z"
            fill={`url(#${uid}-fur-cream)`}
          />
          {/* Tabby tail bands */}
          <path d="M 322 296 Q 344 294 362 304" fill="none" stroke={`url(#${uid}-fur-stripe)`} strokeWidth="7" strokeLinecap="round" opacity="0.72" />
          <path d="M 316 332 Q 338 336 353 348" fill="none" stroke={`url(#${uid}-fur-stripe)`} strokeWidth="7" strokeLinecap="round" opacity="0.72" />
          <path d="M 358 292 C 362 266 352 248 338 246" fill="none" stroke="#ffe0a6" strokeWidth="1.8" opacity="0.52" strokeLinecap="round" />
        </g>

        {/* Plush sitting body, shoulders & tucked cream paws */}
        <g className="portrait-torso">
          <path
            d="M 116 368 C 110 318 142 290 210 290 C 278 290 310 318 304 368 L 312 460 L 108 460 Z"
            fill={`url(#${uid}-fur-orange)`}
            stroke="#753b1a"
            strokeWidth="1.6"
          />
          {/* Warm rim light on body */}
          <path d="M 122 362 C 118 322 146 296 196 294" fill="none" stroke="#ffdba0" strokeWidth="2.1" opacity="0.5" strokeLinecap="round" />
          {/* Shoulder tabby stripes */}
          <path d="M 119 348 Q 140 344 152 354" fill="none" stroke={`url(#${uid}-fur-stripe)`} strokeWidth="6.5" strokeLinecap="round" opacity="0.65" />
          <path d="M 115 376 Q 138 372 151 384" fill="none" stroke={`url(#${uid}-fur-stripe)`} strokeWidth="6.5" strokeLinecap="round" opacity="0.62" />
          <path d="M 301 348 Q 280 344 268 354" fill="none" stroke={`url(#${uid}-fur-stripe)`} strokeWidth="6.5" strokeLinecap="round" opacity="0.65" />
          <path d="M 305 376 Q 282 372 269 384" fill="none" stroke={`url(#${uid}-fur-stripe)`} strokeWidth="6.5" strokeLinecap="round" opacity="0.62" />

          {/* Soft fluffy cream chest bib */}
          <path
            d="M 162 308 C 154 348 158 408 164 460 L 256 460 C 262 408 266 348 258 308 Q 238 322 210 322 Q 182 322 162 308 Z"
            fill={`url(#${uid}-fur-cream)`}
          />
          {/* Fluffy chest fur tufts */}
          <path d="M 184 352 Q 194 366 202 356 Q 210 370 218 356 Q 226 366 236 352" fill="none" stroke="#dec7ac" strokeWidth="1.8" strokeLinecap="round" />

          {/* Cozy cinema ribbon collar & amber star bell */}
          <path
            d="M 148 302 Q 210 330 272 302 L 266 322 Q 210 348 154 322 Z"
            fill={`url(#${uid}-scarf)`}
            stroke="#361415"
            strokeWidth="1.4"
          />
          <path d="M 156 308 Q 210 333 264 308" fill="none" stroke="#e4b36d" strokeWidth="1.4" opacity="0.72" />
          {/* Ribbon tail & star bell */}
          <path d="M 224 331 L 246 356 L 233 360 L 216 336 Z" fill="#6b2b2c" stroke="#361415" strokeWidth="1.1" />
          <circle cx="210" cy="339" r="10.5" fill={`url(#${uid}-bell)`} stroke="#5d3b15" strokeWidth="1.4" />
          <path d="M 210 333 L 211.7 337.2 L 216 338.8 L 211.7 340.4 L 210 344.6 L 208.3 340.4 L 204 338.8 L 208.3 337.2 Z" fill="#684116" opacity="0.75" />
          <circle cx="206.5" cy="335.5" r="2.2" fill="#fff9e2" opacity="0.88" />

          {/* Tucked cream front paws resting at foreground edge */}
          <g>
            <path
              d="M 144 458 C 142 426 156 408 176 410 C 194 412 200 432 196 458 Z"
              fill={`url(#${uid}-fur-cream)`}
              stroke="#c4a487"
              strokeWidth="1.5"
            />
            <path d="M 164 434 L 163 456 M 179 434 L 180 456" stroke="#cfb092" strokeWidth="1.5" strokeLinecap="round" />
            <path
              d="M 276 458 C 278 426 264 408 244 410 C 226 412 220 432 224 458 Z"
              fill={`url(#${uid}-fur-cream)`}
              stroke="#c4a487"
              strokeWidth="1.5"
            />
            <path d="M 256 434 L 257 456 M 241 434 L 240 456" stroke="#cfb092" strokeWidth="1.5" strokeLinecap="round" />
          </g>
        </g>

        {/* Round plush cat head & expressive ear rig */}
        <g className="portrait-head-rig" transform={`translate(${headX} ${headY}) rotate(${headRot} 210 278)`}>
          {/* Left ear */}
          <g transform={`rotate(${-earTilt} 142 152)`}>
            <path
              d="M 118 164 C 102 124 102 82 114 68 C 132 76 160 100 176 128 Z"
              fill={`url(#${uid}-fur-orange)`}
              stroke="#6d3515"
              strokeWidth="1.7"
              strokeLinejoin="round"
            />
            <path d="M 122 150 C 113 122 113 94 120 84 C 134 92 152 110 164 130 Z" fill={`url(#${uid}-ear-inner)`} />
            <path d="M 120 144 Q 134 132 146 140 Q 138 124 152 126" fill="none" stroke="#fff6ea" strokeWidth="3.2" strokeLinecap="round" opacity="0.88" />
            <path d="M 109 102 C 107 86 110 74 116 70" fill="none" stroke="#ffe0a6" strokeWidth="1.8" opacity="0.58" strokeLinecap="round" />
          </g>
          {/* Right ear */}
          <g transform={`rotate(${earTilt} 278 152)`}>
            <path
              d="M 302 164 C 318 124 318 82 306 68 C 288 76 260 100 244 128 Z"
              fill={`url(#${uid}-fur-orange)`}
              stroke="#6d3515"
              strokeWidth="1.7"
              strokeLinejoin="round"
            />
            <path d="M 298 150 C 307 122 307 94 300 84 C 286 92 268 110 256 130 Z" fill={`url(#${uid}-ear-inner)`} />
            <path d="M 300 144 Q 286 132 274 140 Q 282 124 268 126" fill="none" stroke="#fff6ea" strokeWidth="3.2" strokeLinecap="round" opacity="0.88" />
            <path d="M 311 102 C 313 86 310 74 304 70" fill="none" stroke="#c8dcf2" strokeWidth="1.6" opacity="0.4" strokeLinecap="round" />
          </g>

          {/* Sculpted round cat head with fluffy cheek tufts */}
          <path
            d="M 210 112 C 254 112 292 136 304 176 L 315 190 L 304 202 L 314 218 C 306 254 278 286 244 294 Q 210 302 176 294 C 142 286 114 254 106 218 L 116 202 L 105 190 L 116 176 C 128 136 166 112 210 112 Z"
            fill={`url(#${uid}-fur-orange)`}
            stroke="#6f3616"
            strokeWidth="1.65"
            strokeLinejoin="round"
          />
          {/* Fluffy crown tuft */}
          <path d="M 196 114 C 202 98 214 96 222 104 C 216 105 214 109 216 114 Z" fill="#f3a858" stroke="#763b19" strokeWidth="1.15" />

          {/* Soft orange-and-white mask (inverted V cream muzzle & lower cheeks) */}
          <path
            d="M 210 198 C 194 214 166 224 128 232 C 136 268 168 292 210 296 C 252 292 284 268 292 232 C 254 224 226 214 210 198 Z"
            fill={`url(#${uid}-fur-cream)`}
          />
          {/* Fluffy white chin tuft */}
          <path d="M 184 282 Q 210 296 236 282" fill="none" stroke="#e4cfb7" strokeWidth="1.6" strokeLinecap="round" />

          {/* Forehead tabby "M" stripes & cheek markings */}
          <g fill={`url(#${uid}-fur-stripe)`} opacity="0.82">
            <path d="M 206 116 L 214 116 L 212 154 L 208 154 Z" />
            <path d="M 188 122 Q 194 140 198 154 Q 190 144 182 126 Z" />
            <path d="M 232 122 Q 226 140 222 154 Q 230 144 238 126 Z" />
            <path d="M 118 192 Q 134 190 146 196 Q 134 198 120 199 Z" />
            <path d="M 114 208 Q 132 206 144 212 Q 132 214 116 216 Z" />
            <path d="M 302 192 Q 286 190 274 196 Q 286 198 300 199 Z" />
            <path d="M 306 208 Q 288 206 276 212 Q 288 214 304 216 Z" />
          </g>

          {/* Warm rim light on head */}
          <path d="M 122 170 C 136 134 170 116 208 115" fill="none" stroke="#ffe1a8" strokeWidth="2.1" opacity="0.54" strokeLinecap="round" />

          {/* Expressive cat brow tufts */}
          <g transform={`translate(0 ${browY})`}>
            <ellipse cx="164" cy="182" rx="7.5" ry="4" fill="#fff4e4" opacity="0.72" transform={`rotate(${leftBrowRot} 164 182)`} />
            <ellipse cx="256" cy="182" rx="7.5" ry="4" fill="#fff4e4" opacity="0.72" transform={`rotate(${rightBrowRot} 256 182)`} />
          </g>

          {/* Cheek blush */}
          <g opacity={blush}>
            <ellipse cx="152" cy="236" rx="18" ry="10.5" fill={`url(#${uid}-blush)`} />
            <ellipse cx="268" cy="236" rx="18" ry="10.5" fill={`url(#${uid}-blush)`} />
          </g>

          {/* Big luminous cat eyes */}
          {renderCatEye("left", 164, leftLid)}
          {renderCatEye("right", 256, rightLid)}

          {/* Cute pink cat nose */}
          <path
            d="M 203 234 Q 210 230 217 234 Q 215 241.5 210 242.5 Q 205 241.5 203 234 Z"
            fill="#e8858b"
            stroke="#8a4448"
            strokeWidth="1.2"
          />
          <ellipse cx="208.2" cy="235" rx="2.4" ry="1.2" fill="#ffd8db" opacity="0.85" />

          {/* Expressive :3 cat mouth */}
          {renderCatMouth(command.emotion, jaw, pose["--mouth-width"], uid)}

          {/* Delicate curved whiskers */}
          <g stroke="#fff4e6" strokeWidth="1.65" strokeLinecap="round" opacity="0.84">
            <path d="M 142 234 Q 112 228 88 232" fill="none" />
            <path d="M 140 244 Q 110 244 86 250" fill="none" />
            <path d="M 144 254 Q 118 258 96 266" fill="none" />
            <path d="M 278 234 Q 308 228 332 232" fill="none" />
            <path d="M 280 244 Q 310 244 334 250" fill="none" />
            <path d="M 276 254 Q 302 258 324 266" fill="none" />
          </g>
        </g>
      </g>
    </svg>
  );
}
