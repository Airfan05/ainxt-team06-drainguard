import type { ReactNode } from "react";
import "./globals.css";

export const metadata = {
  title: "DrainGuard | Operations Centre",
  description:
    "AI & 5G-Enabled Predictive Drainage Intelligence"
};

export default function RootLayout({
  children
}: {
  children: ReactNode;
}) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
