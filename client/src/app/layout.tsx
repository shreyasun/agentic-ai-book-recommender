import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Librarian Book Recommender",
  description: "Chat with your librarian agent and explore grounded book picks",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="antialiased">{children}</body>
    </html>
  );
}