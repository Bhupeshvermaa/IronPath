/** Starts the service worker (public/sw.js) that keeps the pages on this device. In development it is removed instead: `npm run dev` and `npm start`
 *  share an address, and a kept page would show old code. */
export async function keepPages(): Promise<void> {
  try {
    const workers = navigator.serviceWorker;
    if (!workers) return;
    if (process.env.NODE_ENV === "production") return void (await workers.register("/sw.js", { updateViaCache: "none" }));
    await Promise.all((await workers.getRegistrations()).map((r) => r.unregister()));
    await Promise.all((await caches.keys()).filter((n) => n.startsWith("ironpath-pages-")).map((n) => caches.delete(n)));
  } catch {
    // blocked or private mode: the app works, but a reload needs a signal
  }
}

/** True when a reload without signal would work now. */
export async function pagesKept(): Promise<boolean> {
  try {
    return Boolean(navigator.serviceWorker?.controller && (await caches.match("/ironpath-pages-done")));
  } catch {
    return false;
  }
}
