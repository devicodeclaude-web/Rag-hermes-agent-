/** Types du générateur de variables CSS (script Node, sans TypeScript). */
export declare const TOKENS_PATH: string;
export declare const CSS_PATH: string;
export declare const CSS_EXCLUDED_LAYOUT_KEYS: Set<string>;
export declare const PUBLISHED_SCALE_VARS: Set<string>;

export type DesignTokens = {
  version: string;
  themes: Record<string, Record<string, string>>;
  layout: {
    contentMaxWidth: number;
    navWidth: number;
    navCompactWidth: number;
    headerHeight: number;
    headerHeightMobile: number;
    compactBreakpointPx: number;
    mobileBreakpointPx: number;
    tabletCompactBreakpointPx: number;
    tabletReadingWidthPx: number;
    sourcesColumnBreakpointPx: number;
    conversationMinWidthPx: number;
  };
  [key: string]: unknown;
};

export declare function readTokens(): DesignTokens;
export declare function buildCss(tokens: DesignTokens): string;
