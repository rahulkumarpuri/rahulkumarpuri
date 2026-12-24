
(function () {
  "use strict";

  if (window.galleryUpgradeLoaded) return;
  window.galleryUpgradeLoaded = true;

  const style = document.createElement("style");

  style.textContent = `

    /* =================================
       THREE COLUMN PHOTO GALLERY
    ================================= */

    .cards-grid {
      display: grid !important;
      grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
      gap: 15px !important;
      max-width: 1300px !important;
      padding: 0 18px 25px !important;
    }

    .cards-grid .card {
      min-width: 0 !important;
      width: 100% !important;
      border-radius: 12px !important;
      overflow: hidden !important;
      cursor: pointer !important;
      opacity: 1 !important;
      transform: none !important;
    }

    .cards-grid .card:hover {
      transform: translateY(-3px) !important;
      box-shadow: 0 5px 20px rgba(255,61,127,.2);
    }

    .cards-grid .card-img-wrap {
      width: 100% !important;
      aspect-ratio: 1 / 1 !important;
      height: auto !important;
      overflow: hidden !important;
      position: relative !important;
    }

    .cards-grid .card-img-wrap img {
      width: 100% !important;
      height: 100% !important;
      object-fit: cover !important;
      display: block !important;
    }

    /* Hide details from gallery */

    .cards-grid .card-body,
    .cards-grid .img-badge,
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

    /* =================================
       BOMB ICONS
    ================================= */

    .gf-bomb {
      position: absolute;
      right: 6px;
      bottom: 5px;
      z-index: 5;
      font-size: 17px;
      line-height: 1;
      filter: drop-shadow(0 0 5px #ff3d7f)
              drop-shadow(0 0 8px #ff3d7f);
      pointer-events: none;
    }

    /* =================================
       TERMINAL WINDOW
    ================================= */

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
      max-height: 88vh;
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
      min-height: 48px;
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
      padding: 18px;
      overflow-y: auto;
      background: #080d0b;
    }

    /* =================================
       RESTORE ORIGINAL DETAIL DESIGN
       DO NOT REPLACE ORIGINAL STYLES
    ================================= */

    #gfTerminal .gf-detail-card {
      display: block !important;
      width: 100% !important;
      opacity: 1 !important;
      transform: none !important;
      position: relative !important;
      border-radius: 16px !important;
      overflow: hidden !important;
      background: var(--panel) !important;
      cursor: default !important;
    }

    #gfTerminal .gf-detail-card .card-body {
      display: block !important;
      padding: 20px 24px 28px !important;
      position: relative !important;
      z-index: 2 !important;
    }

    #gfTerminal .gf-detail-card .card-name-heading {
      display: block !important;
    }

    #gfTerminal .gf-detail-card .info-row {
      display: flex !important;
    }

    #gfTerminal .gf-detail-card .phone-block {
      display: block !important;
    }

    #gfTerminal .gf-detail-card .phone-actions {
      display: flex !important;
    }

    #gfTerminal .gf-detail-card .btn-call,
    #gfTerminal .gf-detail-card .btn-copy {
      display: inline-flex !important;
    }

    #gfTerminal .gf-detail-card .info-icon {
      display: flex !important;
    }

    #gfTerminal .gf-detail-card .info-lbl,
    #gfTerminal .gf-detail-card .info-val {
      display: block;
    }

    #gfTerminal .terminal-content .gf-detail-card .card-img-wrap {
      display: none !important;
    }

    @media(max-width:620px) {

      .cards-grid {
        grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
        gap: 8px !important;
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

      .gf-bomb {
        font-size: 14px;
        right: 4px;
        bottom: 4px;
      }

      #gfTerminal {
        padding: 8px;
      }

      #gfTerminal .terminal-window {
        max-height: 92vh;
      }

      #gfTerminal .terminal-content {
        padding: 10px;
      }

      #gfTerminal .gf-detail-card .card-body {
        padding: 16px 13px 22px !important;
      }

      #gfTerminal .gf-detail-card .phone-actions {
        flex-direction: column !important;
      }

      #gfTerminal .gf-detail-card .btn-call,
      #gfTerminal .gf-detail-card .btn-copy {
        justify-content: center !important;
      }
    }

  `;

  document.head.appendChild(style);

  /* =================================
     CREATE TERMINAL
  ================================= */

  const terminal = document.createElement("div");

  terminal.id = "gfTerminal";

  terminal.innerHTML = `
    <div class="terminal-window">

      <div class="terminal-header">
        <span>● GF_DATABASE / TERMINAL</span>

        <button class="terminal-close"
          aria-label="Close">×</button>
      </div>

      <div class="terminal-content"></div>

    </div>
  `;

  document.body.appendChild(terminal);

  const content =
    terminal.querySelector(".terminal-content");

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

  /* =================================
     OPEN ORIGINAL DETAILS
  ================================= */

  function openDetails(card) {

    content.innerHTML = "";

    /* Create wrapper with original card classes */

    const detailCard = document.createElement("div");

    detailCard.className =
      "gf-detail-card " +
      (card.classList.contains("ex-card") ? "ex-card " : "") +
      (card.classList.contains("cur-card") ? "cur-card " : "") +
      (card.classList.contains("secret-card") ? "secret-card " : "");

    /* Copy original details without changing them */

    const originalBody = card.querySelector(".card-body");

    if (!originalBody) return;

    const clonedBody = originalBody.cloneNode(true);

    detailCard.appendChild(clonedBody);

    content.appendChild(detailCard);

    /* Show terminal */

    terminal.classList.add("active");

    document.body.style.overflow = "hidden";

    content.scrollTop = 0;
  }

  
/* ==========================================
   HTML STRUCTURE AUTO-REPAIR
   Keeps orphaned details inside their cards.
   ========================================== */

(function repairGirlfriendCards() {

    const grid = document.querySelector('.cards-grid');

    if (!grid) return;

    let currentCard = null;

    // Read cards and detail rows in their original document order.
    const elements = document.querySelectorAll('.card, .info-row');

    elements.forEach(function(element) {

        // Found a new card.
        if (element.classList.contains('card')) {

            currentCard = element;

            // Bring cards accidentally placed outside the grid back.
            if (!grid.contains(element)) {
                grid.appendChild(element);
            }

            return;
        }

        // Ignore details that already belong to a card.
        if (element.classList.contains('info-row')) {

            if (element.closest('.card')) return;

            // Attach orphaned details to the preceding card.
            if (currentCard) {

                let body = currentCard.querySelector('.card-body');

                if (!body) {
                    body = document.createElement('div');
                    body.className = 'card-body';
                    currentCard.appendChild(body);
                }

                body.appendChild(element);
            }
        }

    });

})();


  
  /* =================================
     INITIALIZE GALLERY
  ================================= */

  function initializeCards() {

    document.querySelectorAll(".cards-grid .card")
      .forEach(function(card) {

        if (card.dataset.gfConnected) return;

        card.dataset.gfConnected = "true";

        /* Identify selected bomb profiles */

        const heading = card.querySelector(
          ".card-name-heading"
        );

        const name = heading
          ? heading.innerText.trim().toLowerCase()
          : "";

        const bombNames = [
          "sapna",
          "jyoti singh",
          "ujala giri",
          "Sohani Giri",
          "Nisha Giri",
          "Rina Giri"
        ];

        if (bombNames.includes(name)) {

          const bomb = document.createElement("span");

          bomb.className = "gf-bomb";
          bomb.textContent = "🛡️";

          card.querySelector(".card-img-wrap")
            .appendChild(bomb);
        }

        /* Photo click */

        card.addEventListener("click", function(e) {

          if (e.target.closest("a, button")) return;

          openDetails(card);

        });

      });
  }

  initializeCards();

  /* =================================
     FUTURE AUTOMATIC ENTRIES
  ================================= */

  const observer = new MutationObserver(function() {
    initializeCards();
  });

  observer.observe(document.body, {
    childList: true,
    subtree: true
  });

})();
