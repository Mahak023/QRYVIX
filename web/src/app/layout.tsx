import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  metadataBase: new URL(process.env.NEXT_PUBLIC_SITE_URL || "http://localhost:3000"),
  title: "QRYVIX — Ask. Analyze. Understand.",
  description:
    "AI-Powered Business Intelligence Platform with SQLGlot-verified read-only DuckDB queries, LangGraph orchestration, and real-time KPI analytics.",
  icons: {
    icon: [
      { url: "/qryvix-icon.png", type: "image/png", sizes: "512x512" },
      { url: "/favicon.ico", sizes: "any" },
    ],
    apple: "/qryvix-icon.png",
  },
  openGraph: {
    title: "QRYVIX — Ask. Analyze. Understand.",
    description: "AI-Powered Business Intelligence Platform.",
    images: ["/qryvix-logo-dark.png"],
  },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" data-theme="dark">
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
