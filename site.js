// Small page behaviour, no libraries: the right download for this computer, the "what do you want to do?"
// picker, Mac/Windows install steps, a link-sender for phones, enlarging screenshots, and a soft reveal.
(function () {
  var doc = document.documentElement;
  var calm = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  var $$ = function (sel, root) { return [].slice.call((root || document).querySelectorAll(sel)); };

  // --- Which computer is this? iPads say "Mac" but have touch, so they count as "not a computer" here.
  var plat = (navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || "";
  var touch = navigator.maxTouchPoints || 0;
  var os = /Win/i.test(plat) || /Windows NT/i.test(navigator.userAgent) ? "win"
    : /Mac/i.test(plat) && touch < 2 ? "mac" : "other";
  doc.classList.add(os === "other" ? "not-computer" : "os-" + os);

  // On Windows the Windows button comes first, in the reading and Tab order too (not just visually).
  if (os === "win") {
    $$(".dl-buttons").forEach(function (box) {
      var win = box.querySelector(".dl-win"), mac = box.querySelector(".dl-mac");
      if (win && mac) box.insertBefore(win, mac);
    });
  }

  // --- Tabs with arrow keys (used twice: the task picker and the install steps).
  function tabs(list, onShow, onTouch) {
    var btns = $$('[role="tab"]', list);
    var show = function (b, focus) {
      btns.forEach(function (x) {
        var on = x === b;
        x.setAttribute("aria-selected", on ? "true" : "false");
        x.tabIndex = on ? 0 : -1;
        var panel = document.getElementById(x.getAttribute("aria-controls"));
        if (panel) panel.hidden = !on;
      });
      if (focus) b.focus();
      if (onShow) onShow(b);
    };
    btns.forEach(function (b, i) {
      b.addEventListener("click", function () { show(b); if (onTouch) onTouch(b); });
      b.addEventListener("keydown", function (e) {
        var k = e.key, n = btns.length, j = k === "ArrowRight" ? (i + 1) % n : k === "ArrowLeft" ? (i + n - 1) % n
          : k === "Home" ? 0 : k === "End" ? n - 1 : -1;
        if (j < 0) return;
        e.preventDefault(); show(btns[j], true); if (onTouch) onTouch(btns[j]);
      });
    });
    return { show: show, btns: btns };
  }

  // --- "What do you want to do?": the window shows that screen. It moves on by itself while nobody is
  // pointing at it or using the keyboard there, until someone picks. A pick is kept in the address (#whatsapp…),
  // so a link can open the page on that task.
  var chips = document.querySelector(".chips");
  var tasks = document.querySelector(".tasks");
  if (chips && tasks) {
    var shots = $$(".win-shots img");
    var current = 0, timer = null, seen = false, touched = false, inside = false;
    var keyOf = function (b) { return b.id.replace("t-", ""); };
    var picker;
    picker = tabs(chips, function (b) {
      current = picker ? picker.btns.indexOf(b) : 0;
      var key = keyOf(b);
      shots.forEach(function (img) { img.classList.toggle("on", img.getAttribute("data-for") === key); });
      if (chips.scrollWidth > chips.clientWidth) {   // phones: keep the picked chip in view
        chips.scrollTo({ left: b.offsetLeft - chips.clientWidth / 2 + b.offsetWidth / 2, behavior: calm ? "auto" : "smooth" });
      }
    }, function (b) {
      touched = true; stop();
      if (history.replaceState) history.replaceState(null, "", "#" + keyOf(b));
    });
    var stop = function () { if (timer) { clearInterval(timer); timer = null; } };
    var start = function () {
      if (!timer && !calm && !touched && !inside && seen && !document.hidden) {
        timer = setInterval(function () { picker.show(picker.btns[(current + 1) % picker.btns.length]); }, 5200);
      }
    };
    tasks.addEventListener("pointerenter", function () { inside = true; stop(); });
    tasks.addEventListener("pointerleave", function () { inside = false; start(); });
    tasks.addEventListener("focusin", function () { inside = true; stop(); });
    tasks.addEventListener("focusout", function (e) { if (!tasks.contains(e.relatedTarget)) { inside = false; start(); } });
    document.addEventListener("visibilitychange", function () { if (document.hidden) stop(); else start(); });
    var fromLink = document.getElementById("t-" + location.hash.slice(1));
    if (fromLink && chips.contains(fromLink)) { picker.show(fromLink); touched = true; }
    if ("IntersectionObserver" in window) {
      new IntersectionObserver(function (e) { seen = e[0].isIntersecting; if (seen) start(); else stop(); }, { threshold: 0.25 })
        .observe(document.querySelector(".stage"));
    }
  }

  // --- Install steps: open the visitor's own system first.
  var osTabs = document.querySelector(".os-tabs");
  var install = osTabs && tabs(osTabs);
  if (install && os === "win") install.show(document.getElementById("os-win"));

  // --- On a phone or tablet: say where PhoneHarbor runs and offer to send the link (that comes first there).
  var box = document.querySelector(".elsewhere");
  if (os === "other" && box) {
    box.hidden = false;
    var label = document.querySelector(".nav-dl-label");
    if (label) label.textContent = "Get the link";
    var said = box.querySelector(".copied");
    var tell = function (text) { said.textContent = text; said.hidden = false; };
    document.getElementById("send-link").addEventListener("click", function () {
      var url = location.origin + location.pathname;
      if (navigator.share) {
        navigator.share({ title: "PhoneHarbor", text: "PhoneHarbor for Mac and Windows", url: url })
          .then(function () { tell("Sent. Open the link on your computer."); }, function () {});
        return;
      }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(url).then(function () { tell("Link copied. Paste it into a message or email to yourself."); },
          function () { prompt("Copy this link and send it to yourself:", url); });
        return;
      }
      prompt("Copy this link and send it to yourself:", url);
    });
  }

  // --- After Download on a computer: show the matching install steps (the first launch needs one extra click).
  if (os !== "other") {
    var section = document.getElementById("install");
    var started = section && section.querySelector(".started");
    $$("a.dl-mac, a.dl-win").forEach(function (a) {
      a.addEventListener("click", function () {
        if (!section) return;
        if (install) install.show(document.getElementById(a.classList.contains("dl-win") ? "os-win" : "os-mac"));
        if (started) started.hidden = false;
        setTimeout(function () { section.scrollIntoView({ behavior: calm ? "auto" : "smooth", block: "start" }); }, 700);
      });
    });
  }

  // --- Screenshots in the feature rows open full size (they're real app screens; the text is small at page size).
  var zoom = document.createElement("dialog");
  if (zoom.showModal) {
    zoom.className = "zoom";
    zoom.innerHTML = '<button type="button" aria-label="Close">×</button><img alt="">';
    document.body.appendChild(zoom);
    var big = zoom.querySelector("img");
    zoom.querySelector("button").addEventListener("click", function () { zoom.close(); });
    zoom.addEventListener("click", function (e) { if (e.target === zoom) zoom.close(); });
    $$(".feat .win img, .feat .closeup img").forEach(function (img) {
      img.classList.add("zoomable");
      img.tabIndex = 0;
      img.setAttribute("role", "button");
      img.setAttribute("aria-label", "Enlarge: " + img.alt);
      img.title = "Click to see it full size";
      var open = function () { big.src = img.currentSrc || img.src; big.alt = img.alt; zoom.showModal(); };
      img.addEventListener("click", open);
      img.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
    });
  }

  // --- Soft reveal on scroll. Without the script, or with reduced motion, everything is simply visible.
  if (!calm && "IntersectionObserver" in window) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } });
    }, { rootMargin: "0px 0px -8% 0px" });
    $$(".trust li, .sec-head, .feat-text, .feat .win, .feat .closeup, .grid li, .privacy .cols > div, .wont, .plan-card, .steps li, .faq details, .final").forEach(function (el) {
      if (el.getBoundingClientRect().top < innerHeight) return; // already on screen at load: leave it alone
      el.classList.add("reveal");
      io.observe(el);
    });
  }
})();
