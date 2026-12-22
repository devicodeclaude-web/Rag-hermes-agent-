/**
 * Symbole Hermes — RECONSTRUCTION LOCALE.
 *
 * Ce SVG n'est pas l'actif d'origine : c'est une reconstruction géométrique
 * faite à partir d'une capture, dessinée ici en coordonnées de `viewBox`. Aucun
 * fichier binaire, aucun CDN, aucune police : le tracé est entièrement
 * committé, donc auditable et modifiable.
 *
 * Les couleurs ne sont pas écrites ici : les classes `.mark__*` les prennent
 * dans `base.css`, qui les lit dans les jetons. Les nombres ci-dessous sont des
 * unités de `viewBox` (sans dimension), pas des longueurs CSS : ils décrivent
 * la forme, pas la taille à l'écran, fixée par `--hermes-size-mark-*`.
 */

/** Huit rayons : la géométrie est une donnée du symbole, pas un détail de style. */
export const MARK_RAY_COUNT = 8;

const CENTER = 24;
const RAY_INNER = 6.6;
const RAY_OUTER = 15.2;
const RING_INNER = 18.4;
const RING_OUTER = 22;
const CORE_RADIUS = 3.6;

type Props = {
  /** Libellé accessible. Absent = symbole purement décoratif. */
  label?: string;
  /** Animation très discrète, neutralisée par `prefers-reduced-motion`. */
  animated?: boolean;
  className?: string;
};

function ray(index: number) {
  const angle = (index * 2 * Math.PI) / MARK_RAY_COUNT - Math.PI / 2;
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  return {
    x1: CENTER + cos * RAY_INNER,
    y1: CENTER + sin * RAY_INNER,
    x2: CENTER + cos * RAY_OUTER,
    y2: CENTER + sin * RAY_OUTER,
  };
}

const RAYS = Array.from({ length: MARK_RAY_COUNT }, (_, index) => ray(index));

export function HermesMark({ label, animated = false, className }: Props) {
  const classes = ['mark', animated ? 'mark--animated' : '', className ?? ''].filter(Boolean).join(' ');
  return (
    <svg
      className={classes}
      viewBox="0 0 48 48"
      focusable="false"
      {...(label ? { role: 'img' } : { 'aria-hidden': true })}
    >
      {label && <title>{label}</title>}
      <g className="mark__rings">
        <circle className="mark__ring" cx={CENTER} cy={CENTER} r={RING_OUTER} />
        <circle className="mark__ring" cx={CENTER} cy={CENTER} r={RING_INNER} />
      </g>
      <g className="mark__rays">
        {RAYS.map((line, index) => (
          <line key={index} className="mark__ray" x1={line.x1} y1={line.y1} x2={line.x2} y2={line.y2} />
        ))}
      </g>
      <circle className="mark__core" cx={CENTER} cy={CENTER} r={CORE_RADIUS} />
    </svg>
  );
}
