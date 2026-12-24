import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { KeepPages } from "../components/KeepPages";
import "./globals.css";

export const metadata: Metadata = { title: "Iron Path", description: "Your training and food for today", robots: { index: false } };
export const viewport: Viewport = { width: "device-width", initialScale: 1 };

export default function Layout({ children }: { children: ReactNode }) {
  return (
    <html lang="en-IN">
      <body>{children}<KeepPages /></body>
    </html>
  );
}
