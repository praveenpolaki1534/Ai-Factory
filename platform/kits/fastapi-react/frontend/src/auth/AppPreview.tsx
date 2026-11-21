import clsx from 'clsx';

import { APP_LOGO, APP_NAME } from '@/app/config';

/*
 * A stylised preview of the application beside its sign-in form: a mini dashboard made of the
 * app's real module names, with bars and lines instead of invented numbers. Decorative only
 * (hidden from screen readers): the value points say the same in words.
 */

function Window({ modules }: { modules: string[] }) {
  const [first = APP_NAME, ...rest] = modules;
  return (
    <div className="mini-window">
      <div className="mini-side">
        <span className="mini-brand">
          <img src={APP_LOGO} alt="" />
          <span>{APP_NAME}</span>
        </span>
        {[first, ...rest].slice(0, 5).map((name, index) => (
          <span key={name} className={clsx('mini-nav', index === 0 && 'mini-nav-active')}>
            <i />
            <span>{name}</span>
          </span>
        ))}
      </div>
      <div className="mini-main">
        <div className="mini-top">
          <strong>{first}</strong>
          <i className="mini-pill" />
        </div>
        <div className="mini-stats">
          {[first, ...rest].slice(0, 3).map((name) => (
            <div key={name} className="mini-stat">
              <span>{name}</span>
              <i />
            </div>
          ))}
        </div>
        <div className="mini-chart">
          {Array.from({ length: 12 }, (_, index) => (
            <i key={index} />
          ))}
        </div>
        <div className="mini-rows">
          {[0, 1, 2].map((row) => (
            <div key={row} className="mini-row">
              <i className="mini-dot" />
              <i className="mini-line" />
              <i className="mini-chip" />
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

/** `tile`: the window alone; `collage`: the window with two floating cards at other depths. */
export function AppPreview({ modules, variant = 'tile' }: { modules: string[]; variant?: 'tile' | 'collage' }) {
  const names = modules.length > 0 ? modules : [APP_NAME];
  return (
    <div className={clsx('auth-preview', `auth-preview-${variant}`)} aria-hidden>
      <div className="mini-layer mini-layer-back">
        <Window modules={names} />
      </div>
      {variant === 'collage' ? (
        <>
          <div className="mini-layer mini-layer-mid mini-card mini-donut">
            <i className="mini-ring" />
            <span className="mini-legend">
              {names.slice(0, 3).map((name) => (
                <span key={name}>
                  <i />
                  {name}
                </span>
              ))}
            </span>
          </div>
          <div className="mini-layer mini-layer-front mini-card mini-list">
            <strong>{names[1] ?? names[0]}</strong>
            {[0, 1, 2].map((row) => (
              <span key={row} className="mini-row">
                <i className="mini-dot" />
                <i className="mini-line" />
              </span>
            ))}
          </div>
        </>
      ) : null}
    </div>
  );
}
