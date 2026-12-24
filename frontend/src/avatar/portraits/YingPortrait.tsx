import type { AvatarCommand } from "../../api/client";
import type { PortraitPoseVars } from "../ProceduralCompanion";

export interface CharacterPortraitProps {
  uid: string;
  command: AvatarCommand;
  pose: PortraitPoseVars;
  compact?: boolean;
}

function parseNum(value: string): number {
  const parsed = Number.parseFloat(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function renderAnimeMouth(emotion: AvatarCommand["emotion"], jaw: number, widthScale: number, uid: string) {
  const cx = 210;
  const cy = 236;
  if (jaw >= 0.09) {
    const hw = (emotion === "surprised" ? 9.5 : 13.5) * widthScale * (0.82 + jaw * 0.24);
    const openH = Math.max(4.5, jaw * (emotion === "surprised" ? 20 : 17.5));
    const topY = cy - openH * 0.28;
    const botY = cy + openH * 0.72;
    const upperPath = emotion === "annoyed" || emotion === "thinking"
      ? `M ${cx - hw} ${cy + 1} Q ${cx} ${topY - 1} ${cx + hw} ${cy + 1}`
      : `M ${cx - hw} ${topY + 1.5} Q ${cx} ${topY - 2.4} ${cx + hw} ${topY + 1.5}`;
    const fullPath = `${upperPath} Q ${cx + hw * 0.72} ${botY} ${cx} ${botY} Q ${cx - hw * 0.72} ${botY} ${cx - hw} ${emotion === "annoyed" || emotion === "thinking" ? cy + 1 : topY + 1.5} Z`;
    return (
      <g className="portrait-mouth">
        <path d={fullPath} fill={`url(#${uid}-mouth-cav)`} stroke="#5d2d30" strokeWidth="1.45" strokeLinejoin="round" />
        {openH > 7 && (
          <path
            d={`M ${cx - hw * 0.68} ${topY + 1.2} Q ${cx} ${topY + 3.2} ${cx + hw * 0.68} ${topY + 1.2} Q ${cx} ${topY + 0.2} ${cx - hw * 0.68} ${topY + 1.2} Z`}
            fill="#fff7f0"
            opacity="0.92"
          />
        )}
        {openH > 8 && (
          <ellipse cx={cx} cy={botY - openH * 0.22} rx={hw * 0.56} ry={Math.max(2.2, openH * 0.26)} fill="#d9767a" opacity="0.88" />
        )}
        <path d={`M ${cx - hw * 0.42} ${botY + 3.2} Q ${cx} ${botY + 4.8} ${cx + hw * 0.42} ${botY + 3.2}`} stroke="#d8968a" strokeWidth="1.2" fill="none" strokeLinecap="round" opacity="0.7" />
      </g>
    );
  }

  let line = `M ${cx - 12} ${cy - 0.5} Q ${cx} ${cy + 4.4} ${cx + 12} ${cy - 0.5}`;
  if (emotion === "happy") line = `M ${cx - 14.5} ${cy - 2} Q ${cx} ${cy + 7.2} ${cx + 14.5} ${cy - 2}`;
  else if (emotion === "amused") line = `M ${cx - 13} ${cy} Q ${cx - 3} ${cy + 5.6} ${cx + 5} ${cy + 2.2} Q ${cx + 10} ${cy - 0.4} ${cx + 14.5} ${cy - 3.2}`;
  else if (emotion === "surprised") line = `M ${cx - 6} ${cy} Q ${cx} ${cy + 5.5} ${cx + 6} ${cy} Q ${cx} ${cy - 3.5} ${cx - 6} ${cy} Z`;
  else if (emotion === "thinking") line = `M ${cx - 9} ${cy + 1.5} Q ${cx + 1} ${cy - 0.6} ${cx + 10.5} ${cy - 1.2}`;
  else if (emotion === "touched") line = `M ${cx - 10.5} ${cy + 0.5} Q ${cx} ${cy + 5} ${cx + 10.5} ${cy + 0.5}`;
  else if (emotion === "annoyed") line = `M ${cx - 11} ${cy + 3.4} Q ${cx} ${cy - 2.4} ${cx + 11} ${cy + 3.4}`;
  else if (emotion === "sleepy") line = `M ${cx - 8} ${cy + 1.2} Q ${cx} ${cy + 3.2} ${cx + 8} ${cy + 1.2}`;

  return (
    <g className="portrait-mouth">
      <path d={line} fill={emotion === "surprised" ? "#7e3d42" : "none"} stroke="#6e3639" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      <path d={`M ${cx - 5.5} ${cy + 5.6} Q ${cx} ${cy + 7.1} ${cx + 5.5} ${cy + 5.6}`} stroke="#dca193" strokeWidth="1.25" fill="none" strokeLinecap="round" opacity="0.72" />
    </g>
  );
}

export function YingPortrait({ uid, command, pose, compact = false }: CharacterPortraitProps) {
  const lookX = parseNum(pose["--look-x"]);
  const lookY = parseNum(pose["--look-y"]);
  const headX = parseNum(pose["--head-x"]);
  const headY = parseNum(pose["--head-y"]);
  const headRot = parseNum(pose["--head-rot"]);
  const bodyY = parseNum(pose["--body-y"]);
  const browY = parseNum(pose["--brow-y"]);
  const leftBrowRot = parseNum(pose["--left-brow-rot"]);
  const rightBrowRot = parseNum(pose["--right-brow-rot"]);
  const leftLid = pose["--left-lid"];
  const rightLid = pose["--right-lid"];
  const jaw = pose["--jaw"];
  const blush = pose["--blush"];
  const sparkle = pose["--sparkle"];
  const smilingClosed = command.emotion === "happy" || command.emotion === "amused";

  const renderEye = (side: "left" | "right", cx: number, lid: number) => {
    const dir = side === "left" ? -1 : 1;
    const clipId = `${uid}-eye-${side}`;
    const openRatio = Math.max(0.06, Math.min(1.12, lid));
    const closed = openRatio < 0.26;
    const clipH = 26 * openRatio;
    const clipTop = 194 - clipH * 0.52;
    const ix = cx + lookX * 0.62;
    const iy = 195 + lookY * 0.5;
    return (
      <g key={side} className={`portrait-eye portrait-eye-${side}`}>
        <defs>
          <clipPath id={clipId}>
            <ellipse cx={cx} cy={clipTop + clipH * 0.52} rx="18.5" ry={Math.max(1.8, clipH * 0.52)} />
          </clipPath>
        </defs>
        {closed ? (
          <g>
            <path
              d={smilingClosed
                ? `M ${cx - 17} 196 Q ${cx} 184 ${cx + 17} 196`
                : `M ${cx - 17} 194 Q ${cx} 201.5 ${cx + 17} 194`}
              fill="none"
              stroke="#2a1917"
              strokeWidth="3.2"
              strokeLinecap="round"
            />
            <path
              d={`M ${cx + dir * 13} ${smilingClosed ? 193 : 194} L ${cx + dir * 19.5} ${smilingClosed ? 190 : 192.5}`}
              stroke="#2a1917"
              strokeWidth="1.9"
              strokeLinecap="round"
            />
          </g>
        ) : (
          <g>
            <g clipPath={`url(#${clipId})`}>
              <ellipse cx={cx} cy="195" rx="18.2" ry="14.5" fill={`url(#${uid}-sclera)`} />
              <path d={`M ${cx - 19} 182 Q ${cx} 188 ${cx + 19} 182 L ${cx + 19} 178 L ${cx - 19} 178 Z`} fill="#cfc2be" opacity="0.52" />
              <g transform={`translate(${ix - cx} ${iy - 195})`}>
                <ellipse cx={cx} cy="195.5" rx="11.4" ry="12.6" fill="#3b2016" />
                <ellipse cx={cx} cy="195.8" rx="10.2" ry="11.4" fill={`url(#${uid}-iris)`} />
                <path d={`M ${cx - 8.5} 198.5 Q ${cx} 207.2 ${cx + 8.5} 198.5 Q ${cx} 204.2 ${cx - 8.5} 198.5 Z`} fill="#f9d891" opacity="0.82" />
                <ellipse cx={cx} cy="195.5" rx="5.1" ry="6.1" fill="#231311" />
                <path d={`M ${cx - 10} 186 Q ${cx} 193 ${cx + 10} 186 L ${cx + 10} 183 L ${cx - 10} 183 Z`} fill="#2b1713" opacity="0.55" />
                <ellipse cx={cx - 4.5} cy="189.6" rx="3.4" ry="2.6" fill="#fffdf8" opacity="0.96" />
                <circle cx={cx + 4.4} cy="200.6" r="1.7" fill="#fff6de" opacity="0.9" />
                {sparkle > 0.55 && (
                  <path
                    d={`M ${cx + 4.2} 188.5 L ${cx + 5} 190.7 L ${cx + 7.2} 191.5 L ${cx + 5} 192.3 L ${cx + 4.2} 194.5 L ${cx + 3.4} 192.3 L ${cx + 1.2} 191.5 L ${cx + 3.4} 190.7 Z`}
                    fill="#fff7db"
                    opacity={Math.min(0.95, sparkle)}
                  />
                )}
              </g>
            </g>
            <path
              d={`M ${cx - 18.5} ${194.5 - openRatio * 3} Q ${cx - dir * 2} ${180.5 + (1 - openRatio) * 10} ${cx + 18.5} ${194.5 - openRatio * 3}`}
              fill="none"
              stroke="#261615"
              strokeWidth="3.8"
              strokeLinecap="round"
            />
            <path
              d={`M ${cx + dir * 15} ${191.5 - openRatio * 2} L ${cx + dir * 21.5} ${187.5 - openRatio * 2}`}
              stroke="#261615"
              strokeWidth="2.1"
              strokeLinecap="round"
            />
            <path
              d={`M ${cx - 11} 207.2 Q ${cx} 209.2 ${cx + 11} 207.2`}
              fill="none"
              stroke="#7e534b"
              strokeWidth="1.2"
              strokeLinecap="round"
              opacity="0.72"
            />
            <path
              d={`M ${cx - 12} ${178.5 + (1 - openRatio) * 6} Q ${cx} ${174.5 + (1 - openRatio) * 6} ${cx + 12} ${178.5 + (1 - openRatio) * 6}`}
              fill="none"
              stroke="#b17e6b"
              strokeWidth="1.15"
              strokeLinecap="round"
              opacity="0.78"
            />
          </g>
        )}
      </g>
    );
  };

  return (
    <svg
      className="portrait-svg portrait-ying"
      viewBox={compact ? "64 52 292 292" : "0 0 420 460"}
      preserveAspectRatio="xMidYMax meet"
      aria-hidden="true"
    >
      <defs>
        <radialGradient id={`${uid}-bg-glow`} cx="50%" cy="38%" r="58%">
          <stop offset="0%" stopColor="#e5b86f" stopOpacity="0.24" />
          <stop offset="52%" stopColor="#7a5436" stopOpacity="0.09" />
          <stop offset="100%" stopColor="#1b1a18" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={`${uid}-skin`} x1="25%" y1="10%" x2="78%" y2="95%">
          <stop offset="0%" stopColor="#fff1e6" />
          <stop offset="56%" stopColor="#f8decb" />
          <stop offset="100%" stopColor="#e8bfaa" />
        </linearGradient>
        <linearGradient id={`${uid}-skin-shadow`} x1="0%" y1="0%" x2="0%" y2="100%">
          <stop offset="0%" stopColor="#cfa08c" />
          <stop offset="100%" stopColor="#ebbda9" />
        </linearGradient>
        <linearGradient id={`${uid}-hair-back`} x1="20%" y1="0%" x2="80%" y2="100%">
          <stop offset="0%" stopColor="#5b3428" />
          <stop offset="50%" stopColor="#3e221b" />
          <stop offset="100%" stopColor="#261411" />
        </linearGradient>
        <linearGradient id={`${uid}-hair-main`} x1="15%" y1="5%" x2="88%" y2="92%">
          <stop offset="0%" stopColor="#864f39" />
          <stop offset="44%" stopColor="#603628" />
          <stop offset="100%" stopColor="#3b1f19" />
        </linearGradient>
        <linearGradient id={`${uid}-hair-sheen`} x1="0%" y1="0%" x2="100%" y2="10%">
          <stop offset="0%" stopColor="#f7cc93" stopOpacity="0" />
          <stop offset="28%" stopColor="#f8d29d" stopOpacity="0.62" />
          <stop offset="55%" stopColor="#ffe5be" stopOpacity="0.72" />
          <stop offset="82%" stopColor="#e4a96e" stopOpacity="0.34" />
          <stop offset="100%" stopColor="#e4a96e" stopOpacity="0" />
        </linearGradient>
        <linearGradient id={`${uid}-iris`} x1="50%" y1="0%" x2="50%" y2="100%">
          <stop offset="0%" stopColor="#3e2116" />
          <stop offset="35%" stopColor="#864b27" />
          <stop offset="72%" stopColor="#d08b44" />
          <stop offset="100%" stopColor="#f4cb7d" />
        </linearGradient>
        <linearGradient id={`${uid}-sclera`} x1="50%" y1="0%" x2="50%" y2="100%">
          <stop offset="0%" stopColor="#e7dfdb" />
          <stop offset="32%" stopColor="#fffbf6" />
          <stop offset="100%" stopColor="#f8f2ec" />
        </linearGradient>
        <linearGradient id={`${uid}-cardigan`} x1="15%" y1="0%" x2="85%" y2="100%">
          <stop offset="0%" stopColor="#3c3437" />
          <stop offset="55%" stopColor="#282326" />
          <stop offset="100%" stopColor="#1b181b" />
        </linearGradient>
        <linearGradient id={`${uid}-blouse`} x1="30%" y1="0%" x2="70%" y2="100%">
          <stop offset="0%" stopColor="#fbf4e8" />
          <stop offset="68%" stopColor="#e8dac6" />
          <stop offset="100%" stopColor="#cbb9a1" />
        </linearGradient>
        <linearGradient id={`${uid}-gold`} x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stopColor="#fce4ad" />
          <stop offset="52%" stopColor="#d9aa5c" />
          <stop offset="100%" stopColor="#9d6d31" />
        </linearGradient>
        <radialGradient id={`${uid}-blush`} cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#ef8e84" stopOpacity="0.62" />
          <stop offset="100%" stopColor="#ef8e84" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={`${uid}-mouth-cav`} x1="50%" y1="0%" x2="50%" y2="100%">
          <stop offset="0%" stopColor="#5d2529" />
          <stop offset="100%" stopColor="#944147" />
        </linearGradient>
      </defs>

      {/* Subtle cinema ambient glow */}
      {!compact && (
        <g className="portrait-atmosphere">
          <ellipse cx="210" cy="200" rx="176" ry="190" fill={`url(#${uid}-bg-glow)`} />
          <circle cx="88" cy="112" r="2.2" fill="#f0cb8b" opacity="0.45" />
          <circle cx="336" cy="140" r="1.8" fill="#f0cb8b" opacity="0.38" />
          <circle cx="318" cy="96" r="1.2" fill="#d9e4f5" opacity="0.35" />
        </g>
      )}

      {/* Breathing body rig */}
      <g className="portrait-body-rig" transform={`translate(0 ${bodyY})`}>
        {/* Flowing back chestnut hair */}
        <g className="portrait-hair-back">
          <path
            d="M 122 142 C 95 212 82 318 90 458 L 332 458 C 340 322 326 212 298 142 C 282 94 252 68 210 68 C 168 68 138 94 122 142 Z"
            fill={`url(#${uid}-hair-back)`}
          />
          <path
            d="M 106 266 C 88 320 82 376 76 446 C 95 430 107 405 117 374 Z"
            fill="#321b17"
          />
          <path
            d="M 314 264 C 334 316 340 374 346 444 C 325 426 312 398 302 368 Z"
            fill="#2d1714"
          />
          <path
            d="M 128 140 C 102 208 92 295 96 410"
            fill="none"
            stroke="#eab97c"
            strokeWidth="2.1"
            opacity="0.32"
            strokeLinecap="round"
          />
          <path
            d="M 294 140 C 318 208 328 294 322 406"
            fill="none"
            stroke="#8ea8cc"
            strokeWidth="1.8"
            opacity="0.24"
            strokeLinecap="round"
          />
        </g>

        {/* Shoulders & Cinema-Night Knit Cardigan + Cream Blouse */}
        <g className="portrait-torso">
          <path
            d="M 189 258 L 231 258 L 235 314 Q 210 330 185 314 Z"
            fill={`url(#${uid}-skin)`}
          />
          <path
            d="M 188 261 Q 210 286 232 261 L 233 281 Q 210 296 187 281 Z"
            fill={`url(#${uid}-skin-shadow)`}
            opacity="0.72"
          />
          {/* Clavicle hints */}
          <path d="M 164 318 Q 186 324 202 321" stroke="#d5a693" strokeWidth="1.3" fill="none" strokeLinecap="round" opacity="0.72" />
          <path d="M 256 318 Q 234 324 218 321" stroke="#d5a693" strokeWidth="1.3" fill="none" strokeLinecap="round" opacity="0.72" />

          {/* Cream inner blouse */}
          <path
            d="M 152 314 Q 182 308 189 306 L 210 356 L 231 306 Q 238 308 268 314 L 284 460 L 136 460 Z"
            fill={`url(#${uid}-blouse)`}
          />
          {/* Blouse lapel collar */}
          <path
            d="M 186 303 L 160 325 L 185 352 L 210 356 Z"
            fill="#fcf6ec"
            stroke="#ccb89d"
            strokeWidth="1.3"
          />
          <path
            d="M 234 303 L 260 325 L 235 352 L 210 356 Z"
            fill="#f2e6d5"
            stroke="#c1ab8e"
            strokeWidth="1.3"
          />
          {/* Blouse drape folds */}
          <path d="M 210 356 L 210 458" stroke="#cbb89f" strokeWidth="1.2" opacity="0.65" />
          <path d="M 192 374 Q 200 404 196 446" stroke="#c8b39a" strokeWidth="1.2" fill="none" opacity="0.55" />
          <path d="M 228 376 Q 220 408 225 446" stroke="#c0aa90" strokeWidth="1.2" fill="none" opacity="0.55" />

          {/* Delicate amber star pendant necklace */}
          <path d="M 186 308 Q 210 338 234 308" fill="none" stroke={`url(#${uid}-gold)`} strokeWidth="1.25" opacity="0.88" />
          <path
            d="M 210 325 L 212 330.2 L 217.5 332 L 212 333.8 L 210 339 L 208 333.8 L 202.5 332 L 208 330.2 Z"
            fill={`url(#${uid}-gold)`}
          />

          {/* Dark cinema-charcoal knit cardigan */}
          <path
            d="M 164 311 C 122 320 96 346 86 404 L 78 460 L 176 460 L 185 370 L 166 326 Z"
            fill={`url(#${uid}-cardigan)`}
          />
          <path
            d="M 256 311 C 298 320 324 346 334 404 L 342 460 L 244 460 L 235 370 L 254 326 Z"
            fill={`url(#${uid}-cardigan)`}
          />
          {/* Cardigan ribbed placket & warm rim */}
          <path d="M 166 312 L 185 370 L 176 460" fill="none" stroke="#534648" strokeWidth="5.5" strokeLinecap="round" />
          <path d="M 254 312 L 235 370 L 244 460" fill="none" stroke="#473c3f" strokeWidth="5.5" strokeLinecap="round" />
          <path d="M 155 316 C 118 326 98 352 90 404" fill="none" stroke="#f0c482" strokeWidth="1.8" opacity="0.45" strokeLinecap="round" />
          <path d="M 266 316 C 302 326 322 352 330 404" fill="none" stroke="#89a6cb" strokeWidth="1.5" opacity="0.34" strokeLinecap="round" />
          {/* Sleeve & torso folds */}
          <path d="M 128 362 Q 144 398 134 446" fill="none" stroke="#181517" strokeWidth="2.1" opacity="0.6" strokeLinecap="round" />
          <path d="M 292 362 Q 276 398 286 446" fill="none" stroke="#181517" strokeWidth="2.1" opacity="0.6" strokeLinecap="round" />
          {/* Amber cinema-reel cardigan buttons */}
          <circle cx="178" cy="390" r="4.2" fill={`url(#${uid}-gold)`} stroke="#4e3418" strokeWidth="1" />
          <circle cx="176" cy="426" r="4.2" fill={`url(#${uid}-gold)`} stroke="#4e3418" strokeWidth="1" />
        </g>

        {/* Head & facial expression rig */}
        <g className="portrait-head-rig" transform={`translate(${headX} ${headY}) rotate(${headRot} 210 256)`}>
          {/* Subtle ears peeking behind side hair */}
          <path d="M 146 192 C 136 196 137 215 148 220" fill="#f3d2be" stroke="#c89a85" strokeWidth="1.4" />
          <path d="M 274 192 C 284 196 283 215 272 220" fill="#eec7b2" stroke="#c0917c" strokeWidth="1.4" />
          <circle cx="145" cy="218" r="2.6" fill={`url(#${uid}-gold)`} />
          <circle cx="275" cy="218" r="2.6" fill={`url(#${uid}-gold)`} />

          {/* Natural anime face contour */}
          <path
            d="M 149 162 C 148 118 174 96 210 96 C 246 96 272 118 271 162 C 270 198 265 224 252 242 C 239 258 223 268 210 269 C 197 268 181 258 168 242 C 155 224 150 198 149 162 Z"
            fill={`url(#${uid}-skin)`}
            stroke="#9f705e"
            strokeWidth="1.45"
          />

          {/* Soft cheek blush */}
          <g opacity={blush}>
            <ellipse cx="166" cy="218" rx="18" ry="10.5" fill={`url(#${uid}-blush)`} />
            <ellipse cx="254" cy="218" rx="18" ry="10.5" fill={`url(#${uid}-blush)`} />
            {blush > 0.45 && (
              <g stroke="#df7f7a" strokeWidth="1.15" strokeLinecap="round" opacity="0.52">
                <line x1="158" y1="220" x2="162" y2="215" />
                <line x1="165" y1="221" x2="169" y2="216" />
                <line x1="251" y1="221" x2="255" y2="216" />
                <line x1="258" y1="220" x2="262" y2="215" />
              </g>
            )}
          </g>

          {/* Delicate anime nose */}
          <path d="M 209.5 206 L 207.8 216.2 L 211.2 217.6" fill="none" stroke="#ba8874" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
          <ellipse cx="211.6" cy="212.5" rx="1.6" ry="3.2" fill="#fff8f2" opacity="0.65" />

          {/* Eyes */}
          {renderEye("left", 175, leftLid)}
          {renderEye("right", 245, rightLid)}

          {/* Mouth */}
          {renderAnimeMouth(command.emotion, jaw, pose["--mouth-width"], uid)}

          {/* Forehead cast shadow from bangs */}
          <path
            d="M 154 156 Q 178 171 196 156 Q 214 174 234 155 Q 252 169 266 154 L 266 140 L 154 140 Z"
            fill="#caa08d"
            opacity="0.28"
          />

          {/* Expressive eyebrows */}
          <g transform={`translate(0 ${browY})`}>
            <path
              d="M 157 173.5 Q 174 168.2 191 172.8"
              fill="none"
              stroke="#4d2c22"
              strokeWidth="2.5"
              strokeLinecap="round"
              transform={`rotate(${leftBrowRot} 174 172)`}
            />
            <path
              d="M 229 172.8 Q 246 168.2 263 173.5"
              fill="none"
              stroke="#4d2c22"
              strokeWidth="2.5"
              strokeLinecap="round"
              transform={`rotate(${rightBrowRot} 246 172)`}
            />
          </g>

          {/* Layered chestnut front hair, side framing locks & bangs */}
          <g className="portrait-hair-front">
            {/* Side framing locks */}
            <path
              d="M 152 132 C 136 164 132 222 142 292 C 148 326 155 352 162 368 C 166 340 163 302 158 266 C 154 234 152 194 159 156 Z"
              fill={`url(#${uid}-hair-main)`}
              stroke="#2a1612"
              strokeWidth="1.2"
            />
            <path
              d="M 268 132 C 284 164 288 222 278 292 C 272 326 265 352 258 368 C 254 340 257 302 262 266 C 266 234 268 194 261 156 Z"
              fill={`url(#${uid}-hair-main)`}
              stroke="#2a1612"
              strokeWidth="1.2"
            />
            {/* Upper crown volume */}
            <path
              d="M 134 156 C 132 102 164 68 210 66 C 256 68 288 102 286 156 C 275 132 258 118 236 112 C 216 106 196 107 176 114 C 156 121 144 136 134 156 Z"
              fill={`url(#${uid}-hair-main)`}
              stroke="#2c1713"
              strokeWidth="1.25"
            />
            {/* Wispy anime bangs in distinct sculpted clusters */}
            <path
              d="M 151 124 C 146 146 148 168 158 182 C 160 162 165 144 176 128 Z"
              fill="#5d3527"
            />
            <path
              d="M 168 106 C 160 134 163 162 178 179 C 179 156 184 136 196 114 Z"
              fill={`url(#${uid}-hair-main)`}
              stroke="#331c17"
              strokeWidth="1.1"
            />
            <path
              d="M 192 98 C 188 128 194 158 208 176 C 212 152 214 130 218 102 Z"
              fill={`url(#${uid}-hair-main)`}
              stroke="#331c17"
              strokeWidth="1.1"
            />
            <path
              d="M 212 100 C 216 132 226 158 242 175 C 242 152 238 128 232 104 Z"
              fill={`url(#${uid}-hair-main)`}
              stroke="#331c17"
              strokeWidth="1.1"
            />
            <path
              d="M 232 106 C 244 128 256 154 264 179 C 272 156 270 132 256 112 Z"
              fill="#593225"
              stroke="#2f1914"
              strokeWidth="1.1"
            />
            {/* Playful ahoge & loose crown strands */}
            <path
              d="M 207 69 C 202 52 216 45 227 54 C 218 55 214 61 214 69 Z"
              fill="#724130"
              stroke="#331c16"
              strokeWidth="1.05"
            />
            {/* Angel-ring anime hair highlight */}
            <path
              d="M 150 124 Q 178 106 208 112 Q 240 106 270 124 Q 242 117 209 121 Q 176 117 150 124 Z"
              fill={`url(#${uid}-hair-sheen)`}
            />
            {/* Warm amber rim highlight along crown */}
            <path
              d="M 142 128 C 150 92 178 70 212 69 C 242 69 266 86 276 115"
              fill="none"
              stroke="#f6cc8d"
              strokeWidth="2.1"
              opacity="0.52"
              strokeLinecap="round"
            />
            {/* Cinema film-frame & golden star hairpin on right bangs */}
            <g transform="translate(248 134) rotate(24)">
              <rect x="-13" y="-5" width="24" height="10" rx="2.5" fill="#2c2420" stroke={`url(#${uid}-gold)`} strokeWidth="1.5" />
              <rect x="-9" y="-2.2" width="4.5" height="4.4" rx="0.8" fill="#e9c17a" opacity="0.85" />
              <rect x="-2" y="-2.2" width="4.5" height="4.4" rx="0.8" fill="#e9c17a" opacity="0.85" />
              <path
                d="M 11 -9 L 12.8 -3.4 L 18.5 -1.6 L 12.8 0.2 L 11 5.8 L 9.2 0.2 L 3.5 -1.6 L 9.2 -3.4 Z"
                fill={`url(#${uid}-gold)`}
                stroke="#5d3c16"
                strokeWidth="0.7"
              />
            </g>
          </g>
        </g>
      </g>
    </svg>
  );
}
