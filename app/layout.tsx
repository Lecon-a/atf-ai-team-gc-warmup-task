import type { Metadata } from "next";
import "./globals.css";
export const metadata: Metadata = { title: "Donezo — Your tasks, in order", description: "A simple, secure to-do list for your day." };
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) { return <html lang="en"><body>{children}</body></html>; }
