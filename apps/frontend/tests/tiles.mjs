export async function localTiles(page, fail = false) {
  const requests = [];
  await page.route("https://tile.openstreetmap.org/**", route => {
    const request = route.request();
    requests.push({ url: request.url(), referer: request.headers().referer });
    if (fail) return route.abort();
    return route.fulfill({
      contentType: "image/svg+xml",
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"><rect width="256" height="256" fill="#e9f1f0"/></svg>',
    });
  });
  return requests;
}

export async function mobileWidth(page) {
  return page.evaluate(() => Math.max(document.documentElement.scrollWidth,
    ...Array.from(document.querySelectorAll("main, dialog[open], .workspace"), node =>
      node.scrollWidth + node.getBoundingClientRect().left)));
}
