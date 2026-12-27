import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import type { ReactNode } from "react";
import { KeepPages } from "../components/KeepPages";
import "./globals.css";

export const metadata: Metadata = { title: "Iron Path", description: "Your training and food for today", robots: { index: false } };
// Anek Latin, served from this app and never from another site. Both files are named in every page, so public/sw.js keeps them for reloads without signal.
// Its settings must be written out here: the build reads them without running this file.
const anek = localFont({ src: "./fonts/anek-latin.woff2", weight: "100 800", variable: "--anek", declarations: [{ prop: "font-stretch", value: "75% 125%" }] });
const anekMore = localFont({
  src: "./fonts/anek-latin-extra.woff2", weight: "100 800", variable: "--anek-more", adjustFontFallback: false,
  declarations: [{ prop: "font-stretch", value: "75% 125%" }, { prop: "unicode-range", value: "U+2248" }],
});
export const viewport: Viewport = { width: "device-width", initialScale: 1 };

export default function Layout({ children }: { children: ReactNode }) {
  return (
    <html lang="en-IN" className={`${anek.variable} ${anekMore.variable}`}>
      <body>{children}<KeepPages /></body>
    </html>
  );
}
