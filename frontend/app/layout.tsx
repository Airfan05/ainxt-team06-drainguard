import type { ReactNode } from "react";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-ui",
  display: "swap",
  fallback: ["system-ui", "sans-serif"]
});

const mono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
  display: "swap",
  fallback: ["ui-monospace", "monospace"]
});

export const metadata = {
  title: "DrainGuard | Operations Centre",
  description:
    "AI & 5G-Enabled Predictive Drainage Intelligence"
};

// Sets data-theme and data-sidebar before first paint so neither the
// saved theme nor the sidebar state jumps on load.
const themeScript = `(function(){try{var t=localStorage.getItem('drainguard.theme');if(t!=='dark'&&t!=='light'){t=window.matchMedia('(prefers-color-scheme: light)').matches?'light':'dark';}document.documentElement.setAttribute('data-theme',t);var s=localStorage.getItem('drainguard.sidebar');if(s!=='open'&&s!=='closed'){s=window.innerWidth<=720?'closed':'open';}document.documentElement.setAttribute('data-sidebar',s);if(sessionStorage.getItem('drainguard.welcome')==='seen'){document.documentElement.setAttribute('data-welcome-seen','');}}catch(e){document.documentElement.setAttribute('data-theme','dark');document.documentElement.setAttribute('data-sidebar','open');}})();`;

export default function RootLayout({
  children
}: {
  children: ReactNode;
}) {
  return (
    <html
      lang="en"
      className={`${inter.variable} ${mono.variable}`}
      suppressHydrationWarning
    >
      <head>
        <script
          dangerouslySetInnerHTML={{ __html: themeScript }}
        />
      </head>
      <body>{children}</body>
    </html>
  );
}
