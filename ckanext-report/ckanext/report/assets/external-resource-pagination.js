(function () {
  'use strict';

  const collator = new Intl.Collator('el', {numeric: true, sensitivity: 'base'});

  function paginate(container) {
    const region = container.querySelector('.table-responsive');
    const body = region.querySelector('tbody');
    const head = region.querySelector('thead');
    // Keep focused row links below the sticky header, even when its labels wrap.
    new ResizeObserver(function () {
      region.style.scrollPaddingTop = head.offsetHeight + 'px';
    }).observe(head);
    const headers = Array.from(region.querySelectorAll('thead th[data-sort-type]'));
    const rows = Array.from(body.rows, function (row, index) {
      const values = headers.map(function (header) {
        const cell = row.cells[header.cellIndex];
        const value = cell.dataset.sortValue ?? cell.textContent.trim();
        return header.dataset.sortType === 'text' ? value : Number(value);
      });
      return {row, values, index};
    });
    const select = container.querySelector('select');
    const range = container.querySelector('[data-page-range]');
    const nav = container.querySelector('nav');
    const list = nav.querySelector('ul');
    let page = 1;

    function sortRows(column, direction) {
      const header = headers[column];
      const isText = header.dataset.sortType === 'text';
      rows.sort(function (a, b) {
        const left = a.values[column];
        const right = b.values[column];
        const order = isText ? collator.compare(left, right) : left - right;
        if (order) return direction === 'ascending' ? order : -order;
        // The first column holds the organization, domain or dataset name.
        return collator.compare(a.values[0], b.values[0]) || a.index - b.index;
      });
      headers.forEach(th => th.removeAttribute('aria-sort'));
      header.setAttribute('aria-sort', direction);
      page = 1;
    }

    function addButton(label, target, disabled, current) {
      const item = document.createElement('li');
      item.className = 'page-item';
      item.classList.toggle('active', current);
      item.classList.toggle('disabled', disabled);
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'page-link';
      button.textContent = label;
      button.disabled = disabled;
      button.dataset.page = target;
      if (current) button.setAttribute('aria-current', 'page');
      item.appendChild(button);
      list.appendChild(item);
    }

    function render() {
      const size = Number(select.value);
      const start = (page - 1) * size;
      const end = Math.min(start + size, rows.length);
      const totalPages = Math.ceil(rows.length / size);
      body.replaceChildren(...rows.slice(start, end).map(entry => entry.row));
      region.scrollTop = 0;

      const noun = rows.length === 1 ? container.dataset.singular : container.dataset.plural;
      range.textContent = rows.length
        ? 'Εμφάνιση ' + (start + 1) + '–' + end + ' από ' + rows.length + ' ' + noun
        : 'Εμφάνιση 0 ' + noun;
      list.replaceChildren();
      nav.hidden = totalPages <= 1;
      if (nav.hidden) return;

      addButton('Προηγούμενη', page - 1, page === 1, false);
      // Always offer the first and last pages as well as the current neighbourhood.
      const pages = new Set([1, totalPages]);
      const first = totalPages <= 7 ? 1 : Math.max(1, page - 1);
      const last = totalPages <= 7 ? totalPages : Math.min(totalPages, page + 1);
      for (let number = first; number <= last; number++) pages.add(number);
      let previous = 0;
      for (const number of Array.from(pages).sort((a, b) => a - b)) {
        if (number > previous + 1) {
          const gap = document.createElement('li');
          gap.className = 'page-item disabled';
          gap.setAttribute('aria-hidden', 'true');
          gap.innerHTML = '<span class="page-link">…</span>';
          list.appendChild(gap);
        }
        addButton(number, number, false, number === page);
        previous = number;
      }
      addButton('Επόμενη', page + 1, page === totalPages, false);
    }

    headers.forEach(function (header, column) {
      const initial = header.getAttribute('aria-sort');
      if (initial) sortRows(column, initial);

      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'report-sort-button';
      button.textContent = header.textContent;
      const arrow = document.createElement('span');
      arrow.setAttribute('aria-hidden', 'true');
      button.appendChild(arrow);
      header.replaceChildren(button);
      button.addEventListener('click', function () {
        const current = header.getAttribute('aria-sort');
        let direction = header.dataset.sortType === 'count' ? 'descending' : 'ascending';
        if (current) direction = current === 'ascending' ? 'descending' : 'ascending';
        sortRows(column, direction);
        render();
      });
    });
    container.querySelector('[data-page-options]').hidden = rows.length <= 20;
    select.addEventListener('change', function () {
      page = 1;
      render();
    });
    nav.addEventListener('click', function (event) {
      const button = event.target.closest('button[data-page]');
      if (!button || button.disabled || Number(button.dataset.page) === page) return;
      page = Number(button.dataset.page);
      render();
      region.focus({preventScroll: true});
      if (container.getBoundingClientRect().top < 0) container.scrollIntoView({block: 'start'});
    });
    render();
  }

  function initialize() {
    document.querySelectorAll('[data-report-pagination]').forEach(paginate);
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initialize);
  } else {
    initialize();
  }
})();
