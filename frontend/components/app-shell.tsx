"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Download, LibraryBig, Orbit, Satellite, Shield, SunMedium, ThermometerSun } from "lucide-react";

const NAV_ITEMS = [
  { href: "/seviri", label: "SEVIRI", icon: Satellite },
  { href: "/cloud-mask-type", label: "Cloud Mask / Type", icon: Shield },
  { href: "/cth", label: "CTH", icon: ThermometerSun },
  { href: "/sarah", label: "SARAH-3", icon: SunMedium },
  { href: "/about-data", label: "About Data", icon: LibraryBig },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();

  return (
    <div className="app-shell">
      <div className="ambient-orb ambient-orb-left" />
      <div className="ambient-orb ambient-orb-right" />
      <header className="topbar">
        <Link href="/seviri" className="brand-lockup">
          <div className="brand-mark">
            <span />
            <span />
          </div>
          <div>
            <p className="brand-eyebrow">Germany solar forecasting</p>
            <h1>Helios Data Hub</h1>
          </div>
        </Link>
        <nav className="topnav" aria-label="Primary navigation">
          {NAV_ITEMS.map(({ href, label, icon: Icon }) => {
            const active = pathname === href;
            return (
              <Link key={href} href={href} className={`topnav-link${active ? " active" : ""}`}>
                <Icon size={16} />
                <span>{label}</span>
              </Link>
            );
          })}
        </nav>
        <div className="utility-nav">
          <Link href="/workbench" className={`utility-link${pathname === "/workbench" ? " active" : ""}`}>
            <Orbit size={14} />
            <span>Workbench</span>
          </Link>
          <Link href="/downloads" className={`utility-link${pathname === "/downloads" ? " active" : ""}`}>
            <Download size={14} />
            <span>Downloads</span>
          </Link>
        </div>
      </header>
      <main className="page-frame">{children}</main>
      <footer className="dashboard-footer">
        <p>
          © 2026 Helios 2. All rights reserved. Developed by <span>Naoufal El Atmioui</span>.
        </p>
      </footer>
    </div>
  );
}
