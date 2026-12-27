export declare function withBase(html: string, origin: string): string;
export declare function withLocalFonts(html: string, localOrigin: string): string;
export declare function inlineCachedResources(html: string): Promise<string>;
export declare function loadDocHtml(url: string): Promise<string>;
