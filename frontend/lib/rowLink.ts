import type { KeyboardEvent, MouseEvent } from "react";

type Router = { push: (href: string) => void };

// Clicks on these keep their own behaviour (buttons, links, checkboxes, menus) instead of opening the row.
const INTERACTIVE = "a,button,input,select,textarea,label,summary,[role=button],[role=menuitem],[data-row-ignore]";

/**
 * Props that make a whole table row open a detail page: click anywhere on the row, press Enter on it,
 * or Ctrl/Cmd/middle-click to open it in a new tab. Selecting text in a row does not navigate.
 */
export function rowLinkProps(href: string | undefined, router: Router) {
  if (!href) return {};
  const open = (newTab: boolean) => {
    if (newTab) window.open(href, "_blank", "noopener");
    else router.push(href);
  };
  return {
    role: "link",
    tabIndex: 0,
    className: "row-link",
    "aria-label": "Open details",
    onClick: (event: MouseEvent<HTMLElement>) => {
      if ((event.target as HTMLElement).closest(INTERACTIVE)) return;
      if (window.getSelection()?.toString()) return;
      open(event.metaKey || event.ctrlKey);
    },
    onAuxClick: (event: MouseEvent<HTMLElement>) => {
      if (event.button !== 1 || (event.target as HTMLElement).closest(INTERACTIVE)) return;
      open(true);
    },
    onKeyDown: (event: KeyboardEvent<HTMLElement>) => {
      if (event.key !== "Enter" || event.target !== event.currentTarget) return;
      event.preventDefault();
      open(event.metaKey || event.ctrlKey);
    },
  };
}
