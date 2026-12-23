
(function () {
  "use strict";

  if (window.galleryUpgradeLoaded) return;
  window.galleryUpgradeLoaded = true;

  const style = document.createElement("style");

  style.textContent = `
    /* FOUR COLUMN PHOTO GALLERY */

    .cards-grid {
      display: grid !important;
      grid-template-columns: repeat(4, minmax(0, 1fr)) !important;
      gap: 12px !important;
      max-width: 1300px !important;
      padding: 0 16px 25px !important;
    }

    .cards-grid .card {
      min-width: 0 !important;
      width: 100% !important;
      border-radius: 12px !important;
      overflow: hidden !important;
      cursor: pointer !important;
      opacity: 1 !important;
      transform: none !important;
      transition: transform .2s ease,
                  box-shadow .2s ease !important;
    }

    .cards-grid .card:hover {
      transform: translateY(-3px) !important;
      box-shadow: 0 5px 20px rgba(255,61,127,.2);
    }

    .cards-grid .card-img-wrap {
      width: 100% !important;
      height: auto !important;
      aspect-ratio: 1 / 1 !important;
      overflow: hidden !important;
      position: relative !important;
    }

    .cards-grid .card-img-wrap img {
      width: 100% !important;
      height: 100% !important;
      object-fit: cover !important;
      display: block !important;
    }

    /* Hide all information in gallery */

    .cards-grid .card-body {
      display: none !important;
    }

    .cards-grid .img-badge {
      display: none !important;
    }

    .cards-grid .img-name-overlay {
      display: none !important;
    }

    .cards-grid .num-badge {
      width: 24px !important;
      height: 24px !important;
      top: 5px !important;
      left: 5px !important;
      font-size: 10px !important;
    }

    /* Terminal overlay */

    #gfTerminal {
      position: fixed;
      inset: 0;
      z-index: 10001;
      display: none;
      align-items: center;
      justify-content: center;
      padding: 15px;
      background: rgba(0,0,0,.88);
      backdrop-filter: blur(10px);
    }

    #gfTerminal.active {
      display: flex;
    }

    #gfTerminal .terminal-window {
      width: 100%;
      max-width: 760px;
      max-height: 85vh;
      overflow: hidden;
      display: flex;
      flex-direction: column;
      background: #080d0b;
      border: 1px solid #00e5a055;
      border-radius: 12px;
      box-shadow: 0 0 45px #00e5a022;
      animation: gfTerminalOpen .25s ease;
    }

    @keyframes gfTerminalOpen {
      from {
        opacity: 0;
        transform: scale(.95) translateY(10px);
      }
      to {
        opacity: 1;
        transform: scale(1) translateY(0);
      }
    }

    #gfTerminal .terminal-header {
      height: 48px;
      flex-shrink: 0;
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0 15px;
      background: #101a15;
      border-bottom: 1px solid #00e5a033;
      color: #00e5a0;
      font: 12px monospace;
    }

    #gfTerminal .terminal-close {
      width: 30px;
      height: 30px;
      border: 1px solid #ff456655;
      border-radius: 6px;
      background: #ff456622;
      color: #ff6078;
      font-size: 20px;
      cursor: pointer;
    }

    #gfTerminal .terminal-content {
      padding: 20px;
      overflow-y: auto;
      color: #00e5a0;
      font: 13px/1.7 monospace;
      overflow-wrap: anywhere;
    }

    #gfTerminal .terminal-content .terminal-title {
      color: #f5c842;
      font-size: 17px;
      font-weight: bold;
      margin: 12px 0;
    }

    #gfTerminal .terminal-content .terminal-field {
      padding: 9px 0;
      border-bottom: 1px solid #00e5a018;
    }

    #gfTerminal .terminal-content .terminal-label {
      color: #8a9c91;
      display: block;
      font-size: 10px;
      letter-spacing: 1px;
      text-transform: uppercase;
    }

    #gfTerminal .terminal-content .terminal-value {
      color: #00e5a0;
      white-space: pre-wrap;
    }

    #gfTerminal .terminal-content .terminal-phone {
      display: inline-block;
      margin: 5px 5px 5px 0;
      padding: 5px 9px;
      border: 1px solid #00e5a044;
      border-radius: 5px;
      color: #f5c842;
      text-decoration: none;
    }

    #gfTerminal .terminal-content .terminal-photo {
      width: 100%;
      max-height: 230px;
      object-fit: contain;
      border-radius: 8px;
      margin-bottom: 12px;
      background: #101a15;
    }

    #gfTerminal .terminal-content .terminal-prompt {
      color: #f5c842;
      margin-top: 15px;
    }

    @media(max-width: 620px) {
      .cards-grid {
        grid-template-columns: repeat(4, minmax(0, 1fr)) !important;
        gap: 7px !important;
        padding: 0 9px 20px !important;
      }

      .cards-grid .card {
        border-radius: 7px !important;
      }

      .cards-grid .num-badge {
        width: 19px !important;
        height: 19px !important;
        font-size: 9px !important;
        top: 3px !important;
        left: 3px !important;
      }

      #gfTerminal {
        padding: 8px;
      }

      #gfTerminal .terminal-content {
        padding: 13px;
        font-size: 12px;
      }

      #gfTerminal .terminal-window {
        max-height: 90vh;
      }
    }
  `;

  document.head.appendChild(style);

  /* CREATE TERMINAL */

  const terminal = document.createElement("div");
  terminal.id = "gfTerminal";

  terminal.innerHTML = `
    <div class="terminal-window">

      <div class="terminal-header">
        <span>● GF_DATABASE / TERMINAL</span>
        <button class="terminal-close" aria-label="Close">×</button>
      </div>

      <div class="terminal-content"></div>

    </div>
  `;

  document.body.appendChild(terminal);

  const content = terminal.querySelector(".terminal-content");

  function closeTerminal() {
    terminal.classList.remove("active");
    document.body.style.overflow = "";
  }

  terminal.querySelector(".terminal-close")
    .addEventListener("click", closeTerminal);

  terminal.addEventListener("click", function(e) {
    if (e.target === terminal) closeTerminal();
  });

  document.addEventListener("keydown", function(e) {
    if (e.key === "Escape") closeTerminal();
  });

  /* EXTRACT ORIGINAL DETAILS */

  function openDetails(card) {

    const nameElement =
      card.querySelector(".card-name-heading");

    const name = nameElement
      ? nameElement.innerText.trim()
      : "Unknown";

    const image = card.querySelector(".card-img-wrap img");

    let imageHTML = "";

    if (image && image.getAttribute("src")) {
      imageHTML =
        '<img class="terminal-photo" src="' +
        escapeHTML(image.getAttribute("src")) +
        '" alt="Profile">';
    }

    const details = card.querySelectorAll(
      ".card-body .info-row"
    );

    let output = `
      <div class="terminal-prompt">
        root@gf-database:~$ open_profile
      </div>

      ${imageHTML}

      <div class="terminal-title">
        ${escapeHTML(name)}
      </div>

      <div class="terminal-field">
        <span class="terminal-label">Record ID</span>
        <span class="terminal-value">
          ${escapeHTML(
            card.querySelector(".num-badge")
              ?.innerText.trim() || "N/A"
          )}
        </span>
      </div>
    `;

    details.forEach(function(row) {

      const label = row.querySelector(".info-lbl");

      if (!label) return;

      const labelText = label.innerText.trim();

      const phoneBlocks = row.querySelectorAll(".phone-block");

      let valueHTML = "";

      if (phoneBlocks.length) {

        phoneBlocks.forEach(function(phone) {

          const number = phone.querySelector(".phone-num");
          const tag = phone.querySelector(".phone-tag");

          if (!number) return;

          const numberText = number.innerText.trim();

          const phoneLink = numberText.replace(
            /[^0-9+]/g, ""
          );

          valueHTML += `
            <a class="terminal-phone"
               href="tel:${escapeHTML(phoneLink)}">
              ${tag ? escapeHTML(tag.innerText.trim()) + ": " : ""}
              ${escapeHTML(numberText)}
            </a>
          `;
        });

      } else {

        const value = row.querySelector(".info-val");

        if (value) {
          valueHTML = escapeHTML(value.innerText.trim());
        }
      }

      output += `
        <div class="terminal-field">
          <span class="terminal-label">
            ${escapeHTML(labelText)}
          </span>

          <span class="terminal-value">
            ${valueHTML || "N/A"}
          </span>
        </div>
      `;
    });

    output += `
      <div class="terminal-prompt">
        root@gf-database:~$ _
      </div>
    `;

    content.innerHTML = output;

    terminal.classList.add("active");
    document.body.style.overflow = "hidden";
  }

  function escapeHTML(value) {
    return String(value).replace(/[&<>"']/g, function(c) {
      return {
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;"
      }[c];
    });
  }

  /* CONNECT ALL EXISTING AND FUTURE CARDS */

  function initializeCards() {

    document.querySelectorAll(".cards-grid .card")
      .forEach(function(card) {

        if (card.dataset.gfConnected) return;

        card.dataset.gfConnected = "true";

        card.addEventListener("click", function(e) {

          if (e.target.closest("a, button")) return;

          openDetails(card);

        });

      });
  }

  initializeCards();

  /* OBSERVE FUTURE ADDITIONS */

  const observer = new MutationObserver(function() {
    initializeCards();
  });

  observer.observe(document.body, {
    childList: true,
    subtree: true
  });

})();
