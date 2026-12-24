import type { AvatarCommand } from "../../api/client";
import type { CharacterPortraitProps } from "./YingPortrait";

function parseNum(value: string): number {
  const parsed = Number.parseFloat(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function renderCheMouth(emotion: AvatarCommand["emotion"], jaw: number, widthScale: number, uid: string) {
  const cx = 210;
  const cy = 240;
  if (jaw >= 0.09) {
    const hw = (emotion === "surprised" ? 9 : 14.5) * widthScale * (0.85 + jaw * 0.22);
    const openH = Math.max(4, jaw * (emotion === "surprised" ? 18 : 15));
    const topY = cy - openH * 0.25;
    const botY = cy + openH * 0.72;
    const d = `M ${cx - hw} ${topY + 1} Q ${cx} ${topY - 1.5} ${cx + hw} ${topY + 1} Q ${cx + hw * 0.75} ${botY} ${cx} ${botY} Q ${cx - hw * 0.75} ${botY} ${cx - hw} ${topY + 1} Z`;
    return (
      <g className="portrait-mouth">
        <path d={d} fill={`url(#${uid}-mouth-cav)`} stroke="#523031" strokeWidth="1.45" strokeLinejoin="round" />
        {openH > 6.5 && (
          <path
            d={`M ${cx - hw * 0.72} ${topY + 1.1} Q ${cx} ${topY + 2.6} ${cx + hw * 0.72} ${topY + 1.1} Q ${cx} ${topY + 0.1} ${cx - hw * 0.72} ${topY + 1.1} Z`}
            fill="#f7f2eb"
            opacity="0.92"
          />
        )}
        {openH > 8 && (
          <ellipse cx={cx} cy={botY - openH * 0.22} rx={hw * 0.52} ry={Math.max(2, openH * 0.24)} fill="#c46c6d" opacity="0.82" />
        )}
        <path d={`M ${cx - 6} ${botY + 3.4} Q ${cx} ${botY + 4.6} ${cx + 6} ${botY + 3.4}`} stroke="#c49581" strokeWidth="1.15" fill="none" strokeLinecap="round" opacity="0.65" />
      </g>
    );
  }

  let line = `M ${cx - 13} ${cy + 0.5} Q ${cx} ${cy + 2.8} ${cx + 13} ${cy - 0.8}`;
  if (emotion === "happy") line = `M ${cx - 15} ${cy - 1.2} Q ${cx} ${cy + 6.4} ${cx + 15.5} ${cy - 2.2}`;
  else if (emotion === "amused") line = `M ${cx - 12} ${cy + 1.2} Q ${cx + 2} ${cy + 3.6} ${cx + 15.5} ${cy - 3.6}`;
  else if (emotion === "surprised") line = `M ${cx - 5.5} ${cy + 0.5} Q ${cx} ${cy + 5.2} ${cx + 5.5} ${cy + 0.5} Q ${cx} ${cy - 3} ${cx - 5.5} ${cy + 0.5} Z`;
  else if (emotion === "thinking") line = `M ${cx - 10} ${cy + 1.4} L ${cx + 10.5} ${cy + 0.2}`;
  else if (emotion === "touched") line = `M ${cx - 11.5} ${cy + 0.8} Q ${cx} ${cy + 4.5} ${cx + 11.5} ${cy + 0.8}`;
  else if (emotion === "annoyed") line = `M ${cx - 12.5} ${cy + 3.2} Q ${cx} ${cy - 2.0} ${cx + 12.5} ${cy + 2.4}`;
  else if (emotion === "sleepy") line = `M ${cx - 9} ${cy + 1.4} Q ${cx} ${cy + 2.8} ${cx + 9} ${cy + 1.4}`;

  return (
    <g className="portrait-mouth">
      <path d={line} fill={emotion === "surprised" ? "#6d3a3c" : "none"} stroke="#613837" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" />
      <path d={`M ${cx - 5} ${cy + 5.6} Q ${cx} ${cy + 6.8} ${cx + 5} ${cy + 5.6}`} stroke="#c99b88" strokeWidth="1.15" fill="none" strokeLinecap="round" opacity="0.62" />
    </g>
  );
}

export function ChePortrait({ uid, command, pose, compact = false }: CharacterPortraitProps) {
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
  const blush = pose["--blush"] * 0.72;
  const sparkle = pose["--sparkle"];
  const smilingClosed = command.emotion === "happy" || command.emotion === "amused";

  const renderEye = (side: "left" | "right", cx: number, lid: number) => {
    const dir = side === "left" ? -1 : 1;
    const clipId = `${uid}-eye-${side}`;
    const openRatio = Math.max(0.06, Math.min(1.12, lid));
    const closed = openRatio < 0.26;
    const clipH = 20.5 * openRatio;
    const clipTop = 191 - clipH * 0.52;
    const ix = cx + lookX * 0.65;
    const iy = 192 + lookY * 0.45;
    return (
      <g key={side} className={`portrait-eye portrait-eye-${side}`}>
        <defs>
          <clipPath id={clipId}>
            <ellipse cx={cx} cy={clipTop + clipH * 0.52} rx="18" ry={Math.max(1.6, clipH * 0.52)} />
          </clipPath>
        </defs>
        {closed ? (
          <path
            d={smilingClosed
              ? `M ${cx - 16.5} 193 Q ${cx} 184.5 ${cx + 16.5} 193`
              : `M ${cx - 16.5} 192 Q ${cx} 197.5 ${cx + 16.5} 192`}
            fill="none"
            stroke="#1b212d"
            strokeWidth="3.0"
            strokeLinecap="round"
          />
        ) : (
          <g>
            <g clipPath={`url(#${clipId})`}>
              <ellipse cx={cx} cy="192" rx="17.8" ry="11.2" fill={`url(#${uid}-sclera)`} />
              <path d={`M ${cx - 18} 181 Q ${cx} 186.5 ${cx + 18} 181 L ${cx + 18} 178 L ${cx - 18} 178 Z`} fill="#bcc3cf" opacity="0.55" />
              <g transform={`translate(${ix - cx} ${iy - 192})`}>
                <ellipse cx={cx} cy="192.4" rx="9.8" ry="10.4" fill="#182233" />
                <ellipse cx={cx} cy="192.6" rx="8.6" ry="9.3" fill={`url(#${uid}-iris)`} />
                <path d={`M ${cx - 6.8} 195 Q ${cx} 201.5 ${cx + 6.8} 195 Q ${cx} 199.2 ${cx - 6.8} 195 Z`} fill="#b9d9f0" opacity="0.78" />
                <ellipse cx={cx} cy="192.2" rx="4.2" ry="4.8" fill="#111723" />
                <path d={`M ${cx - 9} 184 Q ${cx} 190 ${cx + 9} 184 L ${cx + 9} 181 L ${cx - 9} 181 Z`} fill="#172030" opacity="0.58" />
                <ellipse cx={cx - 3.8} cy="188.2" rx="2.7" ry="2.1" fill="#f7fbff" opacity="0.95" />
                <circle cx={cx + 3.6} cy="196.4" r="1.4" fill="#e5f2ff" opacity="0.88" />
                {sparkle > 0.65 && (
                  <circle cx={cx + 4.1} cy="188.6" r="1.35" fill="#fff5d8" opacity={sparkle * 0.85} />
                )}
              </g>
            </g>
            <path
              d={`M ${cx - 17.5} ${192 - openRatio * 2.2} Q ${cx - dir * 1.5} ${181.5 + (1 - openRatio) * 8} ${cx + 17.5} ${191.5 - openRatio * 2.2}`}
              fill="none"
              stroke="#191f2a"
              strokeWidth="3.5"
              strokeLinecap="round"
            />
            <path
              d={`M ${cx - 10} 202.2 Q ${cx} 203.6 ${cx + 10} 202.2`}
              fill="none"
              stroke="#6b5c5c"
              strokeWidth="1.1"
              strokeLinecap="round"
              opacity="0.62"
            />
            <path
              d={`M ${cx - 12.5} ${180 + (1 - openRatio) * 4.5} Q ${cx} ${177 + (1 - openRatio) * 4.5} ${cx + 12.5} ${180 + (1 - openRatio) * 4.5}`}
              fill="none"
              stroke="#a8806d"
              strokeWidth="1.1"
              strokeLinecap="round"
              opacity="0.72"
            />
          </g>
        )}
      </g>
    );
  };

  return (
    <svg
      className="portrait-svg portrait-che"
      viewBox={compact ? "64 52 292 292" : "0 0 420 460"}
      preserveAspectRatio="xMidYMax meet"
      aria-hidden="true"
    >
      <defs>
        <radialGradient id={`${uid}-bg-glow`} cx="50%" cy="38%" r="58%">
          <stop offset="0%" stopColor="#86a5c7" stopOpacity="0.22" />
          <stop offset="52%" stopColor="#c59c63" stopOpacity="0.09" />
          <stop offset="100%" stopColor="#18191b" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={`${uid}-skin`} x1="22%" y1="8%" x2="80%" y2="95%">
          <stop offset="0%" stopColor="#fbece0" />
          <stop offset="58%" stopColor="#f0d5c0" />
          <stop offset="100%" stopColor="#dcb69f" />
        </linearGradient>
        <linearGradient id={`${uid}-skin-shadow`} x1="0%" y1="0%" x2="0%" y2="100%">
          <stop offset="0%" stopColor="#bd917d" />
          <stop offset="100%" stopColor="#dfb9a4" />
        </linearGradient>
        <linearGradient id={`${uid}-hair-back`} x1="25%" y1="0%" x2="75%" y2="100%">
          <stop offset="0%" stopColor="#262f42" />
          <stop offset="60%" stopColor="#1b2230" />
          <stop offset="100%" stopColor="#131722" />
        </linearGradient>
        <linearGradient id={`${uid}-hair-main`} x1="18%" y1="0%" x2="85%" y2="95%">
          <stop offset="0%" stopColor="#3c4b66" />
          <stop offset="48%" stopColor="#263145" />
          <stop offset="100%" stopColor="#171d2a" />
        </linearGradient>
        <linearGradient id={`${uid}-hair-sheen`} x1="0%" y1="0%" x2="100%" y2="12%">
          <stop offset="0%" stopColor="#9ab8dc" stopOpacity="0" />
          <stop offset="32%" stopColor="#a7c4e4" stopOpacity="0.45" />
          <stop offset="58%" stopColor="#e9cf9e" stopOpacity="0.42" />
          <stop offset="86%" stopColor="#8caad0" stopOpacity="0.24" />
          <stop offset="100%" stopColor="#8caad0" stopOpacity="0" />
        </linearGradient>
        <linearGradient id={`${uid}-iris`} x1="50%" y1="0%" x2="50%" y2="100%">
          <stop offset="0%" stopColor="#1a2538" />
          <stop offset="40%" stopColor="#335174" />
          <stop offset="76%" stopColor="#5e8eb8" />
          <stop offset="100%" stopColor="#a8cce8" />
        </linearGradient>
        <linearGradient id={`${uid}-sclera`} x1="50%" y1="0%" x2="50%" y2="100%">
          <stop offset="0%" stopColor="#dee3e9" />
          <stop offset="32%" stopColor="#f9fbfe" />
          <stop offset="100%" stopColor="#eff2f6" />
        </linearGradient>
        <linearGradient id={`${uid}-jacket`} x1="15%" y1="0%" x2="85%" y2="100%">
          <stop offset="0%" stopColor="#343a44" />
          <stop offset="55%" stopColor="#242830" />
          <stop offset="100%" stopColor="#181b21" />
        </linearGradient>
        <linearGradient id={`${uid}-shirt`} x1="25%" y1="0%" x2="75%" y2="100%">
          <stop offset="0%" stopColor="#f4efe7" />
          <stop offset="68%" stopColor="#dfd7ca" />
          <stop offset="100%" stopColor="#c5bba9" />
        </linearGradient>
        <linearGradient id={`${uid}-brass`} x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stopColor="#f7dca3" />
          <stop offset="55%" stopColor="#cc9d56" />
          <stop offset="100%" stopColor="#8a612d" />
        </linearGradient>
        <radialGradient id={`${uid}-blush`} cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#e2877d" stopOpacity="0.48" />
          <stop offset="100%" stopColor="#e2877d" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={`${uid}-mouth-cav`} x1="50%" y1="0%" x2="50%" y2="100%">
          <stop offset="0%" stopColor="#4c2326" />
          <stop offset="100%" stopColor="#843c41" />
        </linearGradient>
      </defs>

      {!compact && (
        <g className="portrait-atmosphere">
          <ellipse cx="210" cy="204" rx="178" ry="192" fill={`url(#${uid}-bg-glow)`} />
          <circle cx="92" cy="128" r="1.9" fill="#9bc0e6" opacity="0.4" />
          <circle cx="332" cy="112" r="2.1" fill="#e9c484" opacity="0.42" />
        </g>
      )}

      <g className="portrait-body-rig" transform={`translate(0 ${bodyY})`}>
        {/* Tapered nape hair behind neck */}
        <g className="portrait-hair-back">
          <path
            d="M 140 170 C 134 214 142 260 158 286 L 176 274 L 182 292 L 238 292 L 246 274 L 262 286 C 278 260 286 214 280 170 Z"
            fill={`url(#${uid}-hair-back)`}
          />
        </g>

        {/* Broad shoulders & layered shirt + tailored cinema jacket */}
        <g className="portrait-torso">
          {/* Neck & collarbone */}
          <path d="M 184 256 L 236 256 L 241 316 Q 210 334 179 316 Z" fill={`url(#${uid}-skin)`} />
          <path d="M 183 262 Q 210 292 237 262 L 238 286 Q 210 301 182 286 Z" fill={`url(#${uid}-skin-shadow)`} opacity="0.72" />
          <path d="M 203 292 Q 210 296 217 292" stroke="#c39582" strokeWidth="1.35" fill="none" strokeLinecap="round" opacity="0.6" />
          <path d="M 176 318 Q 194 326 206 322" stroke="#c39582" strokeWidth="1.25" fill="none" strokeLinecap="round" opacity="0.65" />
          <path d="M 244 318 Q 226 326 214 322" stroke="#c39582" strokeWidth="1.25" fill="none" strokeLinecap="round" opacity="0.65" />

          {/* Inner dark crew tee */}
          <path d="M 176 322 Q 210 342 244 322 L 252 460 L 168 460 Z" fill="#23262c" />
          <path d="M 178 326 Q 210 344 242 326" fill="none" stroke="#454b56" strokeWidth="2.4" />

          {/* Crisp open-collar ivory shirt */}
          <path
            d="M 148 310 L 181 301 L 194 366 L 210 388 L 226 366 L 239 301 L 272 310 L 292 460 L 128 460 Z"
            fill={`url(#${uid}-shirt)`}
          />
          {/* Open shirt collar blades */}
          <path d="M 180 296 L 156 326 L 184 364 L 196 356 L 183 310 Z" fill="#f9f5ee" stroke="#c5bba8" strokeWidth="1.3" />
          <path d="M 240 296 L 264 326 L 236 364 L 224 356 L 237 310 Z" fill="#ece5da" stroke="#bab09c" strokeWidth="1.3" />
          <path d="M 210 388 L 210 460" stroke="#bdb3a1" strokeWidth="1.3" opacity="0.7" />
          <circle cx="210" cy="410" r="2.6" fill="#d3c7b4" stroke="#998f7f" strokeWidth="0.9" />
          <circle cx="210" cy="442" r="2.6" fill="#d3c7b4" stroke="#998f7f" strokeWidth="0.9" />

          {/* Structured dark slate overshirt / cinema jacket */}
          <path
            d="M 164 307 C 114 316 84 342 72 404 L 64 460 L 178 460 L 188 386 L 166 322 Z"
            fill={`url(#${uid}-jacket)`}
          />
          <path
            d="M 256 307 C 306 316 336 342 348 404 L 356 460 L 242 460 L 232 386 L 254 322 Z"
            fill={`url(#${uid}-jacket)`}
          />
          {/* Tailored lapels */}
          <path d="M 164 308 L 136 352 L 154 362 L 146 376 L 184 416 L 188 384 Z" fill="#3a414d" stroke="#181c23" strokeWidth="1.3" />
          <path d="M 256 308 L 284 352 L 266 362 L 274 376 L 236 416 L 232 384 Z" fill="#2f3540" stroke="#181c23" strokeWidth="1.3" />
          {/* Jacket creases & shoulder structure */}
          <path d="M 118 354 Q 134 398 124 452" fill="none" stroke="#15181e" strokeWidth="2.3" opacity="0.65" strokeLinecap="round" />
          <path d="M 302 354 Q 286 398 296 452" fill="none" stroke="#15181e" strokeWidth="2.3" opacity="0.65" strokeLinecap="round" />
          <path d="M 102 332 L 122 366" fill="none" stroke="#454e5d" strokeWidth="1.6" opacity="0.45" strokeLinecap="round" />
          <path d="M 318 332 L 298 366" fill="none" stroke="#454e5d" strokeWidth="1.6" opacity="0.45" strokeLinecap="round" />
          {/* Dual theater rim lights on shoulders */}
          <path d="M 156 311 C 110 321 86 346 76 404" fill="none" stroke="#ecc280" strokeWidth="1.9" opacity="0.45" strokeLinecap="round" />
          <path d="M 264 311 C 310 321 334 346 344 404" fill="none" stroke="#99bce2" strokeWidth="1.8" opacity="0.42" strokeLinecap="round" />
          {/* Subtle brass film-frame lapel pin */}
          <g transform="translate(263 364) rotate(-14)">
            <rect x="-8" y="-4" width="16" height="8" rx="1.8" fill="#1e222a" stroke={`url(#${uid}-brass)`} strokeWidth="1.4" />
            <circle cx="-3.2" cy="0" r="1.6" fill={`url(#${uid}-brass)`} />
            <circle cx="3.2" cy="0" r="1.6" fill={`url(#${uid}-brass)`} />
          </g>
        </g>

        {/* Head & facial expression rig */}
        <g className="portrait-head-rig" transform={`translate(${headX} ${headY}) rotate(${headRot} 210 256)`}>
          {/* Ears */}
          <path d="M 146 184 C 134 188 135 216 149 224" fill="#efd2bc" stroke="#b68a76" strokeWidth="1.4" />
          <path d="M 142 194 Q 146 204 144 214" fill="none" stroke="#c39581" strokeWidth="1.2" />
          <path d="M 274 184 C 286 188 285 216 271 224" fill="#e5c3aa" stroke="#ad806d" strokeWidth="1.4" />
          <path d="M 278 194 Q 274 204 276 214" fill="none" stroke="#ba8c78" strokeWidth="1.2" />

          {/* Cleaner, sharper male anime jawline */}
          <path
            d="M 150 156 C 149 112 174 92 210 92 C 246 92 271 112 270 156 L 268 206 C 266 226 258 242 246 254 L 222 270 Q 210 275 198 270 L 174 254 C 162 242 154 226 152 206 Z"
            fill={`url(#${uid}-skin)`}
            stroke="#946a59"
            strokeWidth="1.45"
          />

          {/* Subtle blush */}
          <g opacity={blush}>
            <ellipse cx="168" cy="216" rx="15" ry="8.5" fill={`url(#${uid}-blush)`} />
            <ellipse cx="252" cy="216" rx="15" ry="8.5" fill={`url(#${uid}-blush)`} />
          </g>

          {/* Defined anime nose bridge */}
          <path d="M 210 198 L 207.2 217.5 L 212.4 219.5" fill="none" stroke="#a67c6a" strokeWidth="1.45" strokeLinecap="round" strokeLinejoin="round" />
          <path d="M 211.5 201 L 210.4 214" fill="none" stroke="#fff6ee" strokeWidth="1.6" opacity="0.45" strokeLinecap="round" />

          {/* Eyes */}
          {renderEye("left", 176, leftLid)}
          {renderEye("right", 244, rightLid)}

          {/* Mouth */}
          {renderCheMouth(command.emotion, jaw, pose["--mouth-width"], uid)}

          {/* Hair cast shadow across brow */}
          <path
            d="M 152 156 Q 176 176 196 154 Q 218 178 242 152 Q 258 168 268 156 L 268 136 L 152 136 Z"
            fill="#bd927f"
            opacity="0.25"
          />

          {/* Firmer male eyebrows */}
          <g transform={`translate(0 ${browY})`}>
            <path
              d="M 156 174 Q 176 168.5 194 173.5 L 193 176.2 Q 175 172 157 176.2 Z"
              fill="#232c3d"
              transform={`rotate(${leftBrowRot} 175 173)`}
            />
            <path
              d="M 226 173.5 Q 244 168.5 264 174 L 263 176.2 Q 245 172 227 176.2 Z"
              fill="#232c3d"
              transform={`rotate(${rightBrowRot} 245 173)`}
            />
          </g>

          {/* Short layered cool-tone anime hair */}
          <g className="portrait-hair-front">
            {/* Crown silhouette with natural short-hair volume */}
            <path
              d="M 134 168 C 128 118 154 74 206 66 C 258 64 292 104 286 168 C 282 184 277 196 270 206 C 272 182 271 154 261 134 C 242 114 218 106 188 112 C 162 118 148 138 146 164 C 145 182 146 194 150 206 C 141 195 136 182 134 168 Z"
              fill={`url(#${uid}-hair-main)`}
              stroke="#121722"
              strokeWidth="1.25"
            />
            {/* Tapered sideburns */}
            <path d="M 148 156 C 144 178 146 202 155 224 C 157 204 157 182 162 162 Z" fill="#232d40" />
            <path d="M 272 156 C 276 178 274 202 265 224 C 263 204 263 182 258 162 Z" fill="#1e2738" />
            {/* Sculpted asymmetric swept fringe clusters */}
            <path
              d="M 158 116 C 146 140 144 166 154 184 C 159 164 166 144 180 124 Z"
              fill="#2b374d"
              stroke="#141a26"
              strokeWidth="1.05"
            />
            <path
              d="M 178 100 C 164 128 164 160 176 186 C 181 160 189 136 204 108 Z"
              fill={`url(#${uid}-hair-main)`}
              stroke="#141a26"
              strokeWidth="1.1"
            />
            <path
              d="M 196 96 C 186 126 191 158 206 184 C 210 156 213 128 220 100 Z"
              fill={`url(#${uid}-hair-main)`}
              stroke="#141a26"
              strokeWidth="1.1"
            />
            <path
              d="M 216 98 C 216 128 228 158 245 182 C 244 152 240 126 234 102 Z"
              fill={`url(#${uid}-hair-main)`}
              stroke="#141a26"
              strokeWidth="1.1"
            />
            <path
              d="M 236 106 C 248 128 260 154 267 180 C 276 158 274 130 258 110 Z"
              fill="#253044"
              stroke="#141a26"
              strokeWidth="1.05"
            />
            {/* Subtle textured top crown strands */}
            <path d="M 172 80 Q 192 66 218 68 Q 204 75 192 84 Z" fill="#3a4964" opacity="0.7" />
            <path d="M 224 68 C 246 66 266 78 276 96 C 260 86 244 79 224 76 Z" fill="#33415a" opacity="0.65" />
            {/* Layered anime sheen band */}
            <path
              d="M 148 122 Q 182 103 212 110 Q 242 104 272 122 Q 242 115 212 119 Q 180 115 148 122 Z"
              fill={`url(#${uid}-hair-sheen)`}
            />
            {/* Warm key & cool fill rim contours */}
            <path d="M 138 134 C 144 92 174 68 214 67" fill="none" stroke="#f0c789" strokeWidth="2" opacity="0.48" strokeLinecap="round" />
            <path d="M 222 68 C 256 72 280 98 284 138" fill="none" stroke="#9ac0e8" strokeWidth="1.8" opacity="0.44" strokeLinecap="round" />
          </g>
        </g>
      </g>
    </svg>
  );
}
