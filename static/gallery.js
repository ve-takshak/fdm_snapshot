(function () {
  "use strict";

  function buildCaptionEl(slide) {
    var wrap = document.createElement("div");
    wrap.className = "fb-caption";
    wrap.textContent = slide.label || slide.alt || slide.filename || "Screenshot";
    return wrap;
  }

  function initFancybox() {
    if (typeof window.Fancybox === "undefined") return;

    window.Fancybox.bind("[data-fancybox]", {
      theme: "dark",
      Carousel: {
        infinite: false,
        Zoomable: {
          Panzoom: {
            maxScale: 4,
          },
        },
        Thumbs: {
          type: "modern",
          showOnStart: true,
          minCount: 2,
        },
        Toolbar: {
          display: {
            left: ["counter"],
            middle: ["zoomIn", "zoomOut", "toggle1to1", "reset"],
            right: ["download", "openTab", "autoplay", "fullscreen", "thumbs", "close"],
          },
          items: {
            download: {
              tpl: '<button class="f-button" title="Download image" aria-label="Download image"><svg tabindex="-1" width="24" height="24" viewBox="0 0 24 24"><path d="M12 4v11m0 0-4-4m4 4 4-4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/></svg></button>',
              click: function (carousel) {
                var slide = carousel.getSlides()[carousel.getPage()];
                if (!slide || !slide.src) return;
                var a = document.createElement("a");
                a.href = slide.src;
                a.download = slide.filename || "screenshot.png";
                document.body.appendChild(a);
                a.click();
                a.remove();
              },
            },
            openTab: {
              tpl: '<button class="f-button" title="Open full image in new tab" aria-label="Open full image in new tab"><svg tabindex="-1" width="24" height="24" viewBox="0 0 24 24"><path d="M14 4h6v6M10 14 20 4M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></svg></button>',
              click: function (carousel) {
                var slide = carousel.getSlides()[carousel.getPage()];
                if (!slide || !slide.src) return;
                window.open(slide.src, "_blank", "noopener");
              },
            },
          },
        },
        formatCaption: function (_carousel, slide) {
          return buildCaptionEl(slide);
        },
      },
    });
  }

  function createShotFigure(shot, opts) {
    var imgUrl = opts.baseUrl + shot.filename;
    var thumbUrl = (opts.thumbBase || opts.baseUrl) + shot.filename;
    var sec = shot.section || "other";
    var secLabel = (opts.sectionLabels && opts.sectionLabels[sec]) || sec;
    var label = shot.label || shot.filename;

    var fig = document.createElement("figure");
    fig.className = "shot-card" + (shot.is_error ? " err" : "");
    if (shot.id) fig.dataset.id = shot.id;
    fig.dataset.section = sec;
    fig.dataset.error = shot.is_error ? "1" : "0";
    fig.dataset.search = [label, shot.filename, shot.url || "", sec, secLabel].join(" ").toLowerCase();

    var link = document.createElement("a");
    link.className = "shot-link";
    link.href = imgUrl;
    link.setAttribute("data-fancybox", opts.galleryId);
    link.dataset.thumbSrc = thumbUrl;
    link.dataset.filename = shot.filename;
    link.dataset.label = label;
    link.dataset.section = sec;
    link.dataset.sectionLabel = secLabel;
    link.dataset.error = shot.is_error ? "1" : "0";
    if (shot.url) link.dataset.url = shot.url;
    if (opts.runLabel) link.dataset.runLabel = opts.runLabel;

    var img = document.createElement("img");
    img.loading = "lazy";
    img.decoding = "async";
    img.src = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
    img.dataset.src = thumbUrl;
    img.alt = label;
    link.appendChild(img);

    var zoomHint = document.createElement("span");
    zoomHint.className = "shot-zoom";
    zoomHint.textContent = "Inspect";
    link.appendChild(zoomHint);

    var media = document.createElement("div");
    media.className = "shot-media";
    media.appendChild(link);

    var dl = document.createElement("a");
    dl.className = "shot-dl";
    dl.href = imgUrl;
    dl.download = shot.filename || "screenshot.png";
    dl.title = "Download screenshot";
    dl.setAttribute("aria-label", "Download screenshot");
    dl.innerHTML = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4v11m0 0-4-4m4 4 4-4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/></svg>';
    media.appendChild(dl);

    fig.appendChild(media);

    var cap = document.createElement("figcaption");
    var titleRow = document.createElement("div");
    titleRow.className = "shot-title-row";

    var title = document.createElement("span");
    title.className = "shot-label";
    title.title = label;
    title.textContent = label;
    titleRow.appendChild(title);

    var badgeText = shot.is_error ? "error" : secLabel;
    var hasPageUrl = shot.url && /^https?:\/\//i.test(shot.url);
    var badge;
    if (hasPageUrl) {
      badge = document.createElement("a");
      badge.className = "shot-sec shot-sec-link" + (shot.is_error ? " is-err" : "");
      badge.href = shot.url;
      badge.target = "_blank";
      badge.rel = "noopener noreferrer";
      badge.title = "Open page: " + shot.url;
      badge.textContent = badgeText + " ";
      badge.insertAdjacentHTML(
        "beforeend",
        '<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 4h6v6M10 14 20 4M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></svg>'
      );
    } else {
      badge = document.createElement("span");
      badge.className = "shot-sec" + (shot.is_error ? " is-err" : "");
      badge.textContent = badgeText;
    }
    titleRow.appendChild(badge);

    cap.appendChild(titleRow);

    if (shot.url) {
      var urlLine = document.createElement("div");
      urlLine.className = "shot-list-url";
      urlLine.title = shot.url;
      urlLine.textContent = shot.url;
      cap.appendChild(urlLine);
    }
    if (shot.seq) {
      var metaLine = document.createElement("div");
      metaLine.className = "shot-meta-links shot-list-only";
      var seqSpan = document.createElement("span");
      seqSpan.className = "muted shot-seq";
      seqSpan.textContent = "#" + shot.seq;
      metaLine.appendChild(seqSpan);
      cap.appendChild(metaLine);
    }

    fig.appendChild(cap);
    return fig;
  }

  function setupGalleryController(opts) {
    var galleryEl = document.getElementById(opts.galleryElId);
    if (!galleryEl) return null;

    var toolbarEl = opts.toolbarElId ? document.getElementById(opts.toolbarElId) : null;
    var searchEl = opts.searchElId ? document.getElementById(opts.searchElId) : null;
    var openBtn = opts.openBtnId ? document.getElementById(opts.openBtnId) : null;
    var emptyEl = opts.emptyElId ? document.getElementById(opts.emptyElId) : null;
    var activeSection = "all";
    var searchTerm = "";
    var galleryId = opts.galleryId;

    function updateCounts() {
      if (!toolbarEl) return;
      var figures = galleryEl.querySelectorAll("figure.shot-card");
      var counts = { all: figures.length, errors: 0 };
      figures.forEach(function (fig) {
        var sec = fig.dataset.section || "other";
        counts[sec] = (counts[sec] || 0) + 1;
        if (fig.dataset.error === "1") counts.errors += 1;
      });
      toolbarEl.querySelectorAll("[data-filter-section]").forEach(function (btn) {
        var key = btn.dataset.filterSection;
        var count = counts[key] || 0;
        var countEl = btn.querySelector(".pill-count");
        if (countEl) countEl.textContent = String(count);
        if (key !== "all") {
          btn.hidden = count === 0;
        }
      });
    }

    function applyFilter() {
      var figures = galleryEl.querySelectorAll("figure.shot-card");
      var visibleCount = 0;
      figures.forEach(function (fig) {
        var sec = fig.dataset.section || "other";
        var isErr = fig.dataset.error === "1";
        var matchesSection =
          activeSection === "all" ||
          (activeSection === "errors" ? isErr : sec === activeSection);
        var matchesSearch =
          !searchTerm || (fig.dataset.search || "").indexOf(searchTerm) !== -1;
        var show = matchesSection && matchesSearch;
        fig.hidden = !show;
        var link = fig.querySelector("a.shot-link");
        if (link) {
          link.setAttribute("data-fancybox", show ? galleryId : galleryId + "-hidden");
        }
        if (show) visibleCount += 1;
      });

      if (emptyEl) {
        emptyEl.hidden = visibleCount > 0;
      }
      if (openBtn) {
        openBtn.disabled = visibleCount === 0;
      }
    }

    if (toolbarEl) {
      toolbarEl.addEventListener("click", function (ev) {
        var btn = ev.target.closest("[data-filter-section]");
        if (!btn) return;
        activeSection = btn.dataset.filterSection;
        toolbarEl.querySelectorAll("[data-filter-section]").forEach(function (b) {
          b.classList.toggle("active", b === btn);
        });
        applyFilter();
      });
    }

    if (searchEl) {
      searchEl.addEventListener("input", function () {
        searchTerm = searchEl.value.trim().toLowerCase();
        applyFilter();
      });
    }

    if (openBtn) {
      openBtn.addEventListener("click", function () {
        var firstVisible = galleryEl.querySelector(
          'figure.shot-card:not([hidden]) a[data-fancybox="' + galleryId + '"]'
        );
        if (firstVisible) firstVisible.click();
      });
    }

    updateCounts();
    applyFilter();

    return {
      refresh: function () {
        updateCounts();
        applyFilter();
      },
      appendShot: function (shot) {
        var fig = createShotFigure(shot, opts);
        galleryEl.appendChild(fig);
        var img = fig.querySelector("img[data-src]");
        if (img) observeLazyImage(img);
        updateCounts();
        applyFilter();
      },
    };
  }

  var lazyObserver = null;
  function loadImg(img) {
    if (!img || !img.dataset.src) return;
    img.src = img.dataset.src;
    delete img.dataset.src;
  }

  function observeLazyImage(img) {
    if (!img || !img.dataset.src) return;
    if (!lazyObserver) {
      loadImg(img);
      return;
    }
    lazyObserver.observe(img);
  }

  function initLazyImages() {
    var imgs = document.querySelectorAll("img[data-src]");
    if (!imgs.length) return;
    if ("IntersectionObserver" in window) {
      lazyObserver = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          loadImg(entry.target);
          lazyObserver.unobserve(entry.target);
        });
      }, { rootMargin: "300px 0px" });
      imgs.forEach(function (img) { lazyObserver.observe(img); });
    } else {
      imgs.forEach(loadImg);
    }
  }

  function initViewToggles() {
    var STORAGE_KEY = "snapshoting_gallery_view";
    document.querySelectorAll("[data-view-toggle]").forEach(function (toggle) {
      var grid = document.getElementById(toggle.dataset.gridId || "gallery-grid");
      function setView(mode) {
        var isList = mode === "list";
        if (grid) grid.classList.toggle("is-list", isList);
        toggle.querySelectorAll(".view-btn[data-view]").forEach(function (b) {
          var active = b.dataset.view === (isList ? "list" : "grid");
          b.classList.toggle("active", active);
          b.setAttribute("aria-pressed", active ? "true" : "false");
        });
        try { localStorage.setItem(STORAGE_KEY, isList ? "list" : "grid"); } catch (e) {}
      }
      var initial = "grid";
      try {
        var param = new URLSearchParams(window.location.search).get("view");
        if (param === "list" || param === "grid") initial = param;
        else initial = localStorage.getItem(STORAGE_KEY) || "grid";
      } catch (e) {}
      setView(initial);
      toggle.addEventListener("click", function (ev) {
        var b = ev.target.closest(".view-btn[data-view]");
        if (b) setView(b.dataset.view);
      });
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    initViewToggles();
    initLazyImages();
    initFancybox();
  });

  window.SnapshotingGallery = {
    setup: setupGalleryController,
    createShotFigure: createShotFigure,
    observeLazyImage: observeLazyImage,
  };
})();
