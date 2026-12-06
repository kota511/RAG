import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Logo, LogoTile } from "./components/Icons";

// The four shapes of the logo, from SPEC.md 24.1: fill, opacity, path.
const SHAPES = [
  { fill: "#00D1FF", opacity: 1, d: "M11.2 19.6C6.4 19.3 3.3 16.2 3 10.8c3.5.2 6.1 1.6 8.2 4.2z" },
  { fill: "#33DAFF", opacity: 1, d: "M12.8 19.6c4.8-.3 7.9-3.4 8.2-8.8-3.5.2-6.1 1.6-8.2 4.2z" },
  { fill: "#00D1FF", opacity: 0.55, d: "M11.2 13.2C9.9 10.3 8 8.4 5.6 7.2c.2 1.2.5 2.2.9 3.1 1.7.6 3.3 1.5 4.7 2.9z" },
  { fill: "#33DAFF", opacity: 0.55, d: "M12.8 13.2c1.3-2.9 3.2-4.8 5.6-6-.2 1.2-.5 2.2-.9 3.1-1.7.6-3.3 1.5-4.7 2.9z" },
];

const attr = (el: Element, name: string) => el.getAttribute(name);
/** The opacity of a shape, whether it is set as `opacity` or as `fill-opacity`. 1 when not set. */
const opacityOf = (el: Element) => Number(attr(el, "opacity") ?? attr(el, "fill-opacity") ?? 1);

describe("24.1 Logo", () => {
  it("draws exactly four paths, in the agreed order, with the agreed fill, opacity and shape", () => {
    const { container } = render(<Logo />);
    const paths = [...container.querySelectorAll("path")];
    expect(paths.map((p) => attr(p, "d"))).toEqual(SHAPES.map((s) => s.d));
    expect(paths.map((p) => attr(p, "fill")?.toUpperCase())).toEqual(SHAPES.map((s) => s.fill));
    expect(paths.map(opacityOf)).toEqual(SHAPES.map((s) => s.opacity));
  });

  it("puts the paths inside a group that moves them up by 1.4", () => {
    const { container } = render(<Logo />);
    const group = container.querySelector("svg > g");
    expect(group).not.toBeNull();
    expect(attr(group!, "transform")).toBe("translate(0 -1.4)");
    expect(group!.querySelectorAll("path")).toHaveLength(4);
    expect(container.querySelectorAll("path")).toHaveLength(4);
  });

  it("has no stroked line: no line, no stroke on the svg, the group or any path", () => {
    const { container } = render(<Logo />);
    expect(container.querySelectorAll("line, polyline, rect, circle")).toHaveLength(0);
    for (const el of container.querySelectorAll("svg, g, path")) {
      const stroke = attr(el, "stroke");
      expect(stroke === null || stroke === "none").toBe(true);
    }
  });

  it("keeps viewBox 0 0 24 24 and aria-hidden", () => {
    const { container } = render(<Logo />);
    const svg = container.querySelector("svg")!;
    expect(attr(svg, "viewBox")).toBe("0 0 24 24");
    expect(attr(svg, "aria-hidden")).toBe("true");
  });

  it.each([20, 28, 64])("keeps the size prop (size %i)", (size) => {
    const { container } = render(<Logo size={size} />);
    const svg = container.querySelector("svg")!;
    expect(attr(svg, "width")).toBe(String(size));
    expect(attr(svg, "height")).toBe(String(size));
  });

  it("uses a default size of 20", () => {
    const { container } = render(<Logo />);
    expect(attr(container.querySelector("svg")!, "width")).toBe("20");
  });
});

describe("24.1 LogoTile", () => {
  it.each([false, true])("shows the new logo (small = %s)", (small) => {
    const { container } = render(<LogoTile small={small} />);
    expect([...container.querySelectorAll("path")].map((p) => attr(p, "d"))).toEqual(SHAPES.map((s) => s.d));
    expect(container.querySelectorAll("[stroke]:not([stroke='none'])")).toHaveLength(0);
  });
});

describe("24.2 the browser-tab icon", () => {
  const svgText = readFileSync(join(process.cwd(), "public", "assets", "shu.svg"), "utf8");
  const doc = new DOMParser().parseFromString(svgText, "image/svg+xml");

  it("parses as an svg", () => {
    expect(doc.documentElement.nodeName).toBe("svg");
    expect(doc.querySelector("parsererror")).toBeNull();
  });

  it("has the four logo paths, in order, after the dark rounded square", () => {
    const tile = doc.querySelector("rect");
    expect(tile).not.toBeNull();
    expect(attr(tile!, "fill")?.toLowerCase()).toBe("#171923");
    const paths = [...doc.querySelectorAll("path")];
    expect(paths.map((p) => attr(p, "d"))).toEqual(SHAPES.map((s) => s.d));
    for (const path of paths) {
      expect(tile!.compareDocumentPosition(path) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
  });

  it("matches what Logo renders: same shapes, fills and opacities", () => {
    const { container } = render(<Logo />);
    const fromLogo = [...container.querySelectorAll("path")];
    const fromFile = [...doc.querySelectorAll("path")];
    expect(fromFile.map((p) => attr(p, "d"))).toEqual(fromLogo.map((p) => attr(p, "d")));
    expect(fromFile.map((p) => attr(p, "fill")?.toUpperCase())).toEqual(fromLogo.map((p) => attr(p, "fill")?.toUpperCase()));
    expect(fromFile.map(opacityOf)).toEqual(fromLogo.map(opacityOf));
  });

  it("has no old stroked wing or line left", () => {
    expect(doc.querySelectorAll("path[stroke]:not([stroke='none'])")).toHaveLength(0);
    expect(svgText).not.toContain("M3 4h7v8.5");
    expect(svgText).not.toContain("M4 19.5h16");
  });
});

describe("24.3 the 習 sign", () => {
  const files = (dir: string): string[] =>
    readdirSync(dir).flatMap((name) => {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) return files(path);
      return /\.(tsx?|css)$/.test(name) && !/\.test\./.test(name) ? [path] : [];
    });
  const sources = files(join(process.cwd(), "src")).map((path) => ({ path, text: readFileSync(path, "utf8") }));

  it("no code comment in the page says the logo draws 習", () => {
    const icons = readFileSync(join(process.cwd(), "src", "components", "Icons.tsx"), "utf8");
    expect(icons).not.toContain("習");
    const comments = sources.flatMap(({ path, text }) =>
      text.split("\n").filter((line) => /(\/\/|\/\*|^\s*\*)/.test(line) && line.includes("習")).map((line) => `${path}: ${line}`));
    expect(comments).toEqual([]);
  });

  it("the sign-in line stays, as real text", () => {
    const signIn = readFileSync(join(process.cwd(), "src", "components", "SignIn.tsx"), "utf8");
    expect(signIn).toContain("習 · SHŪ · TO LEARN BY PRACTICE");
  });
});
