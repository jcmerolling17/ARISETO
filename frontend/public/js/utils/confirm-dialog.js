// frontend/public/js/utils/confirm-dialog.js

import { t } from '../i18n/i18n.js';

let dialog = null;

/** The one confirm dialog, made on first use and labelled again each time it opens. */
function ensureDialog() {
  if (dialog) return dialog;
  dialog = document.createElement('dialog');
  dialog.className = 'admin-dialog';
  dialog.setAttribute('aria-labelledby', 'confirm-dialog-title');
  dialog.innerHTML = `
    <form method="dialog" class="admin-dialog__body">
      <h2 id="confirm-dialog-title" class="admin-dialog__title" data-title></h2>
      <p class="admin-dialog__text" data-text></p>
      <div class="admin-dialog__actions admin-dialog__actions--stack">
        <button type="submit" value="confirm" class="btn btn--solid btn--block btn--rounded" data-confirm></button>
        <button type="submit" value="cancel" class="link-plain" autofocus data-cancel></button>
      </div>
    </form>`;
  document.body.append(dialog);
  return dialog;
}

/**
 * Asks before an action (Phase 17B: remove, leave, cancel, decline). title is the question;
 * text explains what happens. danger colours the confirm button red. Resolves true when the
 * member confirms.
 */
export function confirmAction({ title, text = '', confirm, danger = false }) {
  const box = ensureDialog();
  box.querySelector('[data-title]').textContent = title;
  const body = box.querySelector('[data-text]');
  body.textContent = text;
  body.hidden = !text;
  const button = box.querySelector('[data-confirm]');
  button.textContent = confirm;
  button.classList.toggle('admin-dialog__confirm', danger);
  button.classList.toggle('btn--gradient', !danger);
  box.querySelector('[data-cancel]').textContent = t('h.cancel_and_go_back');
  box.returnValue = '';
  return new Promise((resolve) => {
    box.addEventListener('close', () => resolve(box.returnValue === 'confirm'), { once: true });
    box.showModal();
  });
}

/** Closes the dialog when the screen changes, as if Cancel was chosen. */
export function closeConfirm() {
  if (dialog?.open) dialog.close();
}
