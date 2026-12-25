import { useEffect, useState } from 'react';
import { X } from 'lucide-react';
import { useI18n } from '../../i18n';
import { useWorkspace } from '../../state/workspaceStore';

export function PromptDialog() {
  const { tx } = useI18n();
  const { dialogState, resolveDialog } = useWorkspace();
  const [value, setValue] = useState('');

  useEffect(() => {
    if (dialogState?.kind === 'input') {
      setValue(dialogState.defaultValue ?? '');
    }
  }, [dialogState]);

  if (!dialogState) return null;

  const isInput = dialogState.kind === 'input';

  const submit = () => {
    if (isInput) {
      resolveDialog(value);
    } else {
      resolveDialog(true);
    }
  };

  const cancel = () => {
    resolveDialog(isInput ? null : false);
  };

  return (
    <div
      className="modal-backdrop center"
      style={{ zIndex: 250 }}
      onClick={cancel}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.stopPropagation();
          cancel();
        }
      }}
    >
      <div
        className="modal-card"
        style={{ width: 'min(440px, calc(100vw - 28px))' }}
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-labelledby="stratum-dialog-title"
      >
        <div className="modal-head">
          <strong id="stratum-dialog-title" style={{ fontSize: 14.5 }}>
            {dialogState.title}
          </strong>
          <button className="icon-btn" onClick={cancel} aria-label={tx('닫기', 'Close')}>
            <X size={16} />
          </button>
        </div>
        <div className="modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 12, fontSize: 13 }}>
          {dialogState.message && (
            <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.55, color: 'var(--text-normal)' }}>
              {dialogState.message}
            </div>
          )}
          {isInput && (
            <input
              autoFocus
              className="ui-input"
              value={value}
              placeholder={dialogState.placeholder || ''}
              onChange={(e) => setValue(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  submit();
                } else if (e.key === 'Escape') {
                  e.preventDefault();
                  cancel();
                }
              }}
            />
          )}
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
            <button className="ui-btn" onClick={cancel}>
              {dialogState.cancelLabel || tx('취소', 'Cancel')}
            </button>
            <button
              autoFocus={!isInput}
              className={`ui-btn ${dialogState.danger ? 'danger' : 'primary'}`}
              onClick={submit}
            >
              {dialogState.confirmLabel || tx('확인', 'Confirm')}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
