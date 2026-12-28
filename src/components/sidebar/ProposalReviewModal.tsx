import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  Columns2,
  ExternalLink,
  FileDiff,
  FileOutput,
  FileSearch,
  FolderOpen,
  Loader2,
  RefreshCw,
  X,
} from 'lucide-react';
import { api, ApiError } from '../../api/client';
import { isDesktopApp, openWithDefaultApp, pickInboxFile } from '../../api/desktop';
import { useI18n } from '../../i18n';
import { useWorkspace, type ReviewSection } from '../../state/workspaceStore';
import { MarkdownReadingView } from '../editor/MarkdownReadingView';
import type {
  EditProposalDetail,
  EditProposalSummary,
  InboxItem,
  OfficeHealth,
  ProposalStatus,
} from '../../types/vault';

type ModalSection = ReviewSection;
type FilterStatus = ProposalStatus | 'all';
type ExamFilterStatus = 'review_needed' | 'queued' | 'approved' | 'all';
const OFFICE_CATEGORIES_FALLBACK = ['converted'];

const STATUS_LABEL: Record<ProposalStatus, string> = {
  pending: '대기중',
  accepted: '수락됨',
  rejected: '거절됨',
};

const STATUS_CHIP_CLASS: Record<ProposalStatus, string> = {
  pending: 'accent',
  accepted: 'ok',
  rejected: 'warn',
};

const EXAM_STATUS_LABEL: Record<string, string> = {
  queued: '분석 대기',
  review_needed: '검수 대기',
  approved: '승인 완료',
  error: '오류',
};

const EXAM_STATUS_CLASS: Record<string, string> = {
  queued: 'warn',
  review_needed: 'accent',
  approved: 'ok',
  error: 'warn',
};

const RISK_LABEL: Record<string, string> = {
  low: '저위험',
  medium: '중위험',
  high: '고위험',
};

const RISK_CLASS: Record<string, string> = {
  low: 'ok',
  medium: 'accent',
  high: 'warn',
};

export function ProposalReviewModal() {
  const { tx } = useI18n();
  const {
    config,
    modal,
    setModal,
    proposalSection,
    setProposalSection,
    plugins,
    hasInboxContribution,
    requestConfirm,
    openFile,
    openSplitPair,
    loadNote,
    refreshTree,
    refreshGitStatus,
    refreshProposalsCount,
    refreshReviewExamsCount,
    pendingProposalsCount,
    reviewExamsCount,
    notify,
  } = useWorkspace();

  const examEnabled = hasInboxContribution('exam');
  const officeEnabled = hasInboxContribution('office');
  const examPlugin = plugins.find(
    (p) =>
      p.valid &&
      p.enabled &&
      (Array.isArray(p.contributes?.inbox) && p.contributes.inbox.includes('exam') || p.id === 'exam-analyzer')
  );
  const officePlugin = plugins.find(
    (p) =>
      p.valid &&
      p.enabled &&
      (Array.isArray(p.contributes?.inbox) && p.contributes.inbox.includes('office') || p.id === 'office-converter')
  );
  const section: ModalSection =
    proposalSection === 'exams' && !examEnabled
      ? 'proposals'
      : proposalSection === 'office' && !officeEnabled
        ? 'proposals'
        : proposalSection;
  const setSection = setProposalSection;

  // Diff proposals state
  const [filter, setFilter] = useState<FilterStatus>('pending');
  const [items, setItems] = useState<EditProposalSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [checkedIds, setCheckedIds] = useState<string[]>([]);
  const [batchBusy, setBatchBusy] = useState(false);
  const [detail, setDetail] = useState<EditProposalDetail | null>(null);
  const [view, setView] = useState<'diff' | 'preview' | 'edit' | 'user-diff' | 'proposed' | 'current'>('diff');
  const [editableContent, setEditableContent] = useState('');
  const [loadingList, setLoadingList] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [rejectNote, setRejectNote] = useState('');
  const [conflictMsg, setConflictMsg] = useState('');

  // Exam analyzer state
  const [examFilter, setExamFilter] = useState<ExamFilterStatus>('all');
  const [examItems, setExamItems] = useState<InboxItem[]>([]);
  const [examInboxDir, setExamInboxDir] = useState('');
  const [examPathInput, setExamPathInput] = useState('');
  const [examBusy, setExamBusy] = useState(false);

  // Office converter state
  const [officeHealth, setOfficeHealth] = useState<OfficeHealth | null>(null);
  const [officeItems, setOfficeItems] = useState<InboxItem[]>([]);
  const [officePathInput, setOfficePathInput] = useState('');
  const officeCategories = config?.categories?.length ? config.categories : OFFICE_CATEGORIES_FALLBACK;
  const [officeCategory, setOfficeCategory] = useState(officeCategories[0] || 'converted');
  const [officeBusy, setOfficeBusy] = useState(false);

  const fetchList = useCallback(
    async (keepId?: string | null) => {
      setLoadingList(true);
      try {
        const res = await api.proposals(filter);
        setItems(res.proposals || []);
        const nextId =
          keepId && res.proposals.some((p) => p.id === keepId)
            ? keepId
            : res.proposals[0]?.id || null;
        setSelectedId(nextId);
      } catch (err) {
        notify(`검수 목록 로드 실패: ${String(err)}`, 'error');
      } finally {
        setLoadingList(false);
      }
    },
    [filter, notify]
  );

  const fetchExams = useCallback(async () => {
    try {
      const res = await api.inboxItems(examFilter, 'exam-analyzer');
      setExamItems(res.items || []);
      setExamInboxDir(res.inbox_dir || '');
    } catch (err) {
      notify(`시험지 목록 로드 실패: ${String(err)}`, 'error');
    }
  }, [examFilter, notify]);

  const fetchOffice = useCallback(async () => {
    try {
      const [h, res] = await Promise.all([
        api.officeHealth(),
        api.inboxItems('all', 'office-converter'),
      ]);
      setOfficeHealth(h);
      setOfficeItems(res.items || []);
    } catch (err) {
      notify(`문서 변환 목록 로드 실패: ${String(err)}`, 'error');
    }
  }, [notify]);

  useEffect(() => {
    if (modal !== 'proposals') return;
    if (proposalSection === 'proposals' && pendingProposalsCount === 0 && examEnabled && reviewExamsCount > 0) {
      setSection('exams');
    }
  }, [modal]);

  useEffect(() => {
    setCheckedIds([]);
  }, [modal, filter]);

  useEffect(() => {
    if (modal !== 'proposals' || section !== 'proposals') return;
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (e.key === 'ArrowDown' && items.length > 0) {
        e.preventDefault();
        const cur = items.findIndex((x) => x.id === selectedId);
        const next = Math.min(items.length - 1, cur < 0 ? 0 : cur + 1);
        setSelectedId(items[next].id);
      } else if (e.key === 'ArrowUp' && items.length > 0) {
        e.preventDefault();
        const cur = items.findIndex((x) => x.id === selectedId);
        const next = Math.max(0, cur <= 0 ? 0 : cur - 1);
        setSelectedId(items[next].id);
      } else if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && detail && detail.status === 'pending' && !submitting) {
        e.preventDefault();
        void handleAccept(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [modal, section, items, selectedId, detail, submitting]);

  useEffect(() => {
    if (modal !== 'proposals') return;
    setConflictMsg('');
    setRejectNote('');
    void fetchList(selectedId);
  }, [modal, filter]);

  useEffect(() => {
    if (modal !== 'proposals' || section !== 'exams') return;
    void fetchExams();
  }, [modal, section, examFilter, fetchExams]);

  useEffect(() => {
    if (modal !== 'proposals' || section !== 'office') return;
    void fetchOffice();
  }, [modal, section, fetchOffice]);

  useEffect(() => {
    if (modal !== 'proposals' || !selectedId) {
      setDetail(null);
      setConflictMsg('');
      return;
    }
    let alive = true;
    setLoadingDetail(true);
    setConflictMsg('');
    setRejectNote('');
    api
      .readProposal(selectedId)
      .then((res) => {
        if (!alive) return;
        setDetail(res);
        setEditableContent(res.proposed_content || '');
        setView(res.user_modified && res.status === 'accepted' ? 'user-diff' : 'diff');
      })
      .catch((err) => {
        if (!alive) return;
        setDetail(null);
        setEditableContent('');
        notify(`제안 상세 로드 실패: ${String(err)}`, 'error');
      })
      .finally(() => {
        if (alive) setLoadingDetail(false);
      });
    return () => {
      alive = false;
    };
  }, [modal, selectedId, notify]);

  if (modal !== 'proposals') return null;

  const isUserEdited = Boolean(detail && detail.status === 'pending' && editableContent !== detail.proposed_content);

  const handleAccept = async (force: boolean) => {
    if (!detail) return;
    if (force) {
      const ok = await requestConfirm({
        title: tx('강제 덮어쓰기 확인', 'Force Overwrite Confirmation'),
        message: tx(
          `"${detail.path}" 노트가 제안 생성 이후 수정되었습니다.\n그래도 AI 제안으로 덮어쓸까요? (현재 본문은 복구 스냅샷에 자동 백업됩니다.)`,
          `"${detail.path}" was modified after this proposal was created.\nOverwrite anyway? (Current content will be backed up.)`
        ),
        confirmLabel: tx('강제 덮어쓰기', 'Force Overwrite'),
        danger: true,
      });
      if (!ok) return;
    }
    setSubmitting(true);
    setConflictMsg('');
    try {
      await api.acceptProposal(detail.id, {
        force,
        note: rejectNote.trim(),
        decided_by: 'user',
        ...(isUserEdited ? { final_content: editableContent } : {}),
      });
      await Promise.all([
        loadNote(detail.path, true),
        refreshTree(),
        refreshGitStatus(),
        refreshProposalsCount(),
      ]);
      notify(isUserEdited ? tx(`수정본 반영 및 판단 이력 저장 완료: ${detail.path}`, `Saved edited proposal: ${detail.path}`) : tx(`수정 제안 수락 및 적용 완료: ${detail.path}`, `Accepted proposal: ${detail.path}`));
      setRejectNote('');
      await fetchList(filter === 'pending' ? null : detail.id);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setConflictMsg(err.message);
      } else {
        notify(`${tx('수락 실패', 'Accept failed')}: ${String(err)}`, 'error');
      }
    } finally {
      setSubmitting(false);
    }
  };

  const pendingItems = items.filter((it) => it.status === 'pending');
  const lowRiskPendingIds = pendingItems.filter((it) => it.risk_level === 'low').map((it) => it.id);

  const toggleChecked = (id: string) => {
    setCheckedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const handleBatch = async (action: 'accept' | 'reject', ids: string[]) => {
    if (ids.length === 0) return;
    if (action === 'reject') {
      const ok = await requestConfirm({
        title: tx('선택 제안 일괄 거절', 'Reject Selected Proposals'),
        message: tx(`선택한 ${ids.length}건의 제안을 거절할까요?`, `Reject ${ids.length} selected proposals?`),
        confirmLabel: tx('거절', 'Reject'),
        danger: true,
      });
      if (!ok) return;
    }
    setBatchBusy(true);
    try {
      const res = await api.batchProposals(action, ids, rejectNote.trim());
      await Promise.all([refreshTree(), refreshGitStatus(), refreshProposalsCount(), fetchList(null)]);
      setCheckedIds([]);
      const conflictNote = res.conflicts.length > 0 ? tx(` · 충돌 보류 ${res.conflicts.length}건`, ` · ${res.conflicts.length} conflicted`) : '';
      const errNote = res.errors.length > 0 ? tx(` · 실패 ${res.errors.length}건`, ` · ${res.errors.length} failed`) : '';
      notify(
        `${tx(action === 'accept' ? '일괄 수락 완료' : '일괄 거절 완료', action === 'accept' ? 'Batch accepted' : 'Batch rejected')}: ${res.succeeded.length}${tx('건', '')}${conflictNote}${errNote}`,
        res.errors.length > 0 ? 'error' : 'info'
      );
    } catch (err) {
      notify(`${tx('일괄 처리 실패', 'Batch failed')}: ${String(err)}`, 'error');
    } finally {
      setBatchBusy(false);
    }
  };

  const handleReject = async () => {
    if (!detail) return;
    setSubmitting(true);
    try {
      await api.rejectProposal(detail.id, rejectNote);
      await refreshProposalsCount();
      notify(`수정 제안 거절 완료: ${detail.path}`);
      setRejectNote('');
      await fetchList(filter === 'pending' ? null : detail.id);
    } catch (err) {
      notify(`거절 실패: ${String(err)}`, 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const handleExamScan = async () => {
    setExamBusy(true);
    try {
      const res = await api.examScan();
      notify(`inbox/exam 스캔 완료: 신규 ${res.added.length}건 · 중복 ${res.duplicates.length}건`);
      await fetchExams();
    } catch (err) {
      notify(`스캔 실패: ${String(err)}`, 'error');
    } finally {
      setExamBusy(false);
    }
  };

  const examFileInputRef = useRef<HTMLInputElement | null>(null);
  const officeFileInputRef = useRef<HTMLInputElement | null>(null);

  const handleExamPickFile = async () => {
    if (isDesktopApp()) {
      setExamBusy(true);
      try {
        const picked = await pickInboxFile({
          pluginId: examPlugin?.id || 'exam-analyzer',
          subdir: examPlugin?.inbox_config?.subdir || 'exam',
          extensions: examPlugin?.inbox_config?.allowed_extensions?.length
            ? examPlugin.inbox_config.allowed_extensions
            : ['pdf', 'png', 'jpg', 'jpeg', 'webp'],
          title: tx('시험지 파일 선택', 'Select Exam File'),
        });
        if (picked.canceled) return;
        if (!picked.ok || !picked.inboxPath) {
          notify(`파일 선택 실패: ${picked.error || '알 수 없는 오류'}`, 'error');
          return;
        }
        const res = await api.examAnalyze({ file_path: picked.inboxPath });
        await Promise.all([fetchExams(), refreshReviewExamsCount(), refreshTree()]);
        notify(res.duplicate ? '이미 등록된 동일 시험지입니다.' : `시험지 분석 완료: ${res.item.filename}`);
      } catch (err) {
        notify(`시험지 분석 실패: ${String(err)}`, 'error');
      } finally {
        setExamBusy(false);
      }
      return;
    }
    examFileInputRef.current?.click();
  };

  const handleExamFileUploaded = async (file: File | undefined) => {
    if (!file) return;
    setExamBusy(true);
    try {
      const staged = await api.inboxUpload(file, 'exam-analyzer');
      if (staged.duplicate && staged.item.status !== 'queued') {
        notify('이미 등록된 동일 시험지입니다.');
      } else {
        await api.examAnalyze({ item_id: staged.item.id });
        notify(`시험지 분석 완료: ${staged.item.filename}`);
      }
      await Promise.all([fetchExams(), refreshReviewExamsCount(), refreshTree()]);
    } catch (err) {
      notify(`시험지 업로드/분석 실패: ${String(err)}`, 'error');
    } finally {
      setExamBusy(false);
    }
  };

  const handleExamSubmitAndAnalyze = async () => {
    const p = examPathInput.trim();
    if (!p) return;
    setExamBusy(true);
    try {
      const res = await api.examAnalyze({ file_path: p });
      setExamPathInput('');
      await Promise.all([fetchExams(), refreshReviewExamsCount(), refreshTree()]);
      notify(res.duplicate ? '이미 등록된 동일 시험지입니다.' : `시험지 분석 완료: ${res.item.filename}`);
    } catch (err) {
      notify(`시험지 분석 실패: ${String(err)}`, 'error');
    } finally {
      setExamBusy(false);
    }
  };

  const handleExamAnalyzeItem = async (item: InboxItem) => {
    setExamBusy(true);
    try {
      await api.examAnalyze({ item_id: item.id });
      await Promise.all([fetchExams(), refreshReviewExamsCount(), refreshTree()]);
      notify(`시험지 분석 완료 (확인 필요): ${item.filename}`);
    } catch (err) {
      notify(`시험지 분석 실패: ${String(err)}`, 'error');
    } finally {
      setExamBusy(false);
    }
  };

  const handleExamApprove = async (item: InboxItem) => {
    setExamBusy(true);
    try {
      await api.examApprove(item.id);
      await Promise.all([
        fetchExams(),
        refreshReviewExamsCount(),
        refreshTree(),
        item.output_note_path ? loadNote(item.output_note_path, true) : Promise.resolve(),
      ]);
      notify(`시험지 검수 승인 완료: ${item.filename}`);
    } catch (err) {
      notify(`승인 실패: ${String(err)}`, 'error');
    } finally {
      setExamBusy(false);
    }
  };

  const handleOfficeScan = async () => {
    setOfficeBusy(true);
    try {
      const res = await api.officeScan();
      notify(`inbox/office 스캔 완료: 신규 ${res.added.length}건 · 중복 ${res.duplicates.length}건`);
      await fetchOffice();
    } catch (err) {
      notify(`스캔 실패: ${String(err)}`, 'error');
    } finally {
      setOfficeBusy(false);
    }
  };

  const handleOfficePickFile = async () => {
    if (isDesktopApp()) {
      setOfficeBusy(true);
      try {
        const picked = await pickInboxFile({
          pluginId: officePlugin?.id || 'office-converter',
          subdir: officePlugin?.inbox_config?.subdir || 'office',
          extensions: officePlugin?.inbox_config?.allowed_extensions?.length
            ? officePlugin.inbox_config.allowed_extensions
            : ['hwpx', 'hwp', 'docx', 'pptx', 'xlsx', 'csv'],
          title: tx('오피스·한글 문서 선택', 'Select Office / Document File'),
        });
        if (picked.canceled) return;
        if (!picked.ok || !picked.inboxPath) {
          notify(`파일 선택 실패: ${picked.error || '알 수 없는 오류'}`, 'error');
          return;
        }
        const res = await api.officeConvert({
          file_path: picked.inboxPath,
          category: officeCategory,
          render_pdf: true,
        });
        await Promise.all([fetchOffice(), refreshTree()]);
        notify(res.duplicate ? '이미 변환된 동일 문서입니다.' : `문서 변환 완료: ${res.item.filename}`);
      } catch (err) {
        notify(`문서 변환 실패: ${String(err)}`, 'error');
      } finally {
        setOfficeBusy(false);
      }
      return;
    }
    officeFileInputRef.current?.click();
  };

  const handleOfficeFileUploaded = async (file: File | undefined) => {
    if (!file) return;
    setOfficeBusy(true);
    try {
      const staged = await api.inboxUpload(file, 'office-converter');
      if (staged.duplicate && staged.item.status === 'converted') {
        notify('이미 변환된 동일 문서입니다.');
      } else {
        await api.officeConvert({ item_id: staged.item.id, category: officeCategory, render_pdf: true });
        notify(`문서 변환 완료: ${staged.item.filename}`);
      }
      await Promise.all([fetchOffice(), refreshTree()]);
    } catch (err) {
      notify(`문서 업로드/변환 실패: ${String(err)}`, 'error');
    } finally {
      setOfficeBusy(false);
    }
  };

  const handleOfficeSubmitAndConvert = async () => {
    const p = officePathInput.trim();
    if (!p) return;
    setOfficeBusy(true);
    try {
      const res = await api.officeConvert({ file_path: p, category: officeCategory, render_pdf: true });
      setOfficePathInput('');
      await Promise.all([fetchOffice(), refreshTree()]);
      notify(res.duplicate ? '이미 변환된 동일 문서입니다.' : `문서 변환 완료: ${res.item.filename}`);
    } catch (err) {
      notify(`문서 변환 실패: ${String(err)}`, 'error');
    } finally {
      setOfficeBusy(false);
    }
  };

  const handleOfficeConvertItem = async (item: InboxItem) => {
    setOfficeBusy(true);
    try {
      await api.officeConvert({ item_id: item.id, category: officeCategory, render_pdf: true });
      await Promise.all([fetchOffice(), refreshTree()]);
      notify(`문서 변환 완료: ${item.filename}`);
    } catch (err) {
      notify(`문서 변환 실패: ${String(err)}`, 'error');
    } finally {
      setOfficeBusy(false);
    }
  };

  const handleOpenOriginalApp = async (targetPath: string) => {
    const res = await openWithDefaultApp(targetPath);
    if (!res.ok) notify(`기본 앱 열기 실패: ${res.error || '알 수 없는 오류'}`, 'error');
  };

  const filterTabs: { id: FilterStatus; label: string }[] = [
    { id: 'pending', label: '대기중' },
    { id: 'accepted', label: '수락됨' },
    { id: 'rejected', label: '거절됨' },
    { id: 'all', label: '전체' },
  ];

  const examFilterTabs: { id: ExamFilterStatus; label: string }[] = [
    { id: 'all', label: '전체' },
    { id: 'review_needed', label: '검수 대기' },
    { id: 'queued', label: '분석 대기' },
    { id: 'approved', label: '승인 완료' },
  ];

  return (
    <div className="modal-backdrop center" onClick={() => setModal(null)}>
      <div
        className="modal-card"
        style={{ width: 'min(1080px, calc(100vw - 32px))', maxHeight: '85vh' }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0, flexWrap: 'wrap' }}>
            <FileDiff size={16} style={{ color: 'var(--color-lavender)' }} />
            <strong style={{ fontSize: 14.5 }}>{tx('검수 센터', 'Review Center')}</strong>
            <div className="md-mode-seg">
              <button
                className={`md-mode-btn ${section === 'proposals' ? 'active' : ''}`}
                onClick={() => setSection('proposals')}
              >
                {tx('AI 수정 제안', 'AI Proposals')} {pendingProposalsCount > 0 ? `(${pendingProposalsCount})` : ''}
              </button>
              {examEnabled && (
                <button
                  className={`md-mode-btn ${section === 'exams' ? 'active' : ''}`}
                  onClick={() => setSection('exams')}
                >
                  {tx('시험지 검수', 'Exam Review')} {reviewExamsCount > 0 ? `(${reviewExamsCount})` : ''}
                </button>
              )}
              {officeEnabled && (
                <button
                  className={`md-mode-btn ${section === 'office' ? 'active' : ''}`}
                  onClick={() => setSection('office')}
                >
                  {tx('문서 변환', 'Doc Converter')}
                </button>
              )}
            </div>
            {section === 'proposals' && (
              <div className="md-mode-seg">
                {filterTabs.map((t) => (
                  <button
                    key={t.id}
                    className={`md-mode-btn ${filter === t.id ? 'active' : ''}`}
                    onClick={() => setFilter(t.id)}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
            )}
          </div>
          <button className="icon-btn" onClick={() => setModal(null)}>
            <X size={16} />
          </button>
        </div>

        {section === 'proposals' ? (
          <div style={{ display: 'grid', gridTemplateColumns: '280px 1fr', flex: 1, minHeight: 440, overflow: 'hidden' }}>
            <div style={{ borderRight: '1px solid var(--border-subtle)', overflowY: 'auto', padding: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
              {filter === 'pending' && pendingItems.length > 0 && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, paddingBottom: 6, borderBottom: '1px solid var(--border-subtle)' }}>
                  <button
                    className="chip"
                    onClick={() =>
                      setCheckedIds(checkedIds.length === pendingItems.length ? [] : pendingItems.map((it) => it.id))
                    }
                  >
                    {checkedIds.length === pendingItems.length ? tx('전체 해제', 'Deselect') : tx('전체 선택', 'Select all')}
                  </button>
                  {lowRiskPendingIds.length > 0 && (
                    <button
                      className="chip ok"
                      disabled={batchBusy}
                      onClick={() => void handleBatch('accept', lowRiskPendingIds)}
                    >
                      {tx(`저위험 수락 (${lowRiskPendingIds.length})`, `Accept low-risk (${lowRiskPendingIds.length})`)}
                    </button>
                  )}
                  {checkedIds.length > 0 && (
                    <>
                      <button
                        className="chip accent"
                        disabled={batchBusy}
                        onClick={() => void handleBatch('accept', checkedIds)}
                      >
                        {tx(`선택 수락 (${checkedIds.length})`, `Accept (${checkedIds.length})`)}
                      </button>
                      <button
                        className="chip warn"
                        disabled={batchBusy}
                        onClick={() => void handleBatch('reject', checkedIds)}
                      >
                        {tx('거절', 'Reject')}
                      </button>
                    </>
                  )}
                </div>
              )}
              {loadingList && (
                <div style={{ padding: 14, fontSize: 12.5, color: 'var(--text-faint)' }}>{tx('목록을 불러오는 중...', 'Loading proposals...')}</div>
              )}
              {!loadingList && items.length === 0 && (
                <div style={{ padding: 14, fontSize: 12.5, color: 'var(--text-faint)', textAlign: 'center' }}>
                  {tx('해당 상태의 수정 제안이 없습니다.', 'No proposals in this status.')}
                </div>
              )}
              {!loadingList &&
                items.map((item) => {
                  const fileName = item.path.split('/').pop() || item.path;
                  return (
                    <div
                      key={item.id}
                      className={`tl-item ${selectedId === item.id ? 'active' : ''}`}
                      style={{ padding: '8px 10px' }}
                      onClick={() => setSelectedId(item.id)}
                    >
                      {item.status === 'pending' && (
                        <input
                          type="checkbox"
                          checked={checkedIds.includes(item.id)}
                          onClick={(e) => e.stopPropagation()}
                          onChange={() => toggleChecked(item.id)}
                          style={{ marginTop: 3, flexShrink: 0 }}
                        />
                      )}
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, marginBottom: 3 }}>
                          <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--text-bright)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {fileName}
                          </span>
                          <span className={`chip ${STATUS_CHIP_CLASS[item.status]}`} style={{ fontSize: 10, padding: '0 6px', flexShrink: 0 }}>
                            {tx(STATUS_LABEL[item.status], item.status)}
                          </span>
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 10.5, marginBottom: 3, flexWrap: 'wrap' }}>
                          <span className="chip" style={{ fontSize: 10, padding: '0 5px' }}>{item.source || 'mcp'}</span>
                          {item.risk_level && (
                            <span className={`chip ${RISK_CLASS[item.risk_level] || ''}`} style={{ fontSize: 10, padding: '0 5px' }}>
                              {tx(RISK_LABEL[item.risk_level] || item.risk_level, item.risk_level)}
                            </span>
                          )}
                          {item.auto_approved && (
                            <span className="chip ok" style={{ fontSize: 10, padding: '0 5px' }}>{tx('자동 승인', 'Auto Approved')}</span>
                          )}
                          {item.user_modified && (
                            <span className="chip accent" style={{ fontSize: 10, padding: '0 5px' }}>{tx('수정 반영', 'User Edited')}</span>
                          )}
                          {item.status === 'accepted' && !item.auto_approved && item.decided_by === 'user' && !item.user_modified && (
                            <span className="chip ok" style={{ fontSize: 10, padding: '0 5px' }}>{tx('직접 수락', 'Accepted')}</span>
                          )}
                          <span style={{ color: 'rgb(var(--color-green-rgb))' }}>+{item.stats.added}</span>
                          <span style={{ color: 'rgb(var(--color-red-rgb))' }}>-{item.stats.removed}</span>
                        </div>
                        {item.reason && (
                          <div style={{ fontSize: 11.5, color: 'var(--text-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {item.reason}
                          </div>
                        )}
                        <div style={{ fontSize: 10.5, color: 'var(--text-faint)', marginTop: 2 }}>
                          {item.created_at.replace('T', ' ').slice(0, 16)}
                        </div>
                      </div>
                    </div>
                  );
                })}
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', minHeight: 0, background: 'var(--bg-primary)' }}>
              {detail && (
                <>
                  <div style={{ padding: '8px 12px', borderBottom: '1px solid var(--border-subtle)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, background: 'var(--bg-secondary)' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flex: 1, flexWrap: 'wrap' }}>
                      <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--text-normal)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {detail.path}
                      </span>
                      {detail.risk_level && (
                        <span className={`chip ${RISK_CLASS[detail.risk_level] || ''}`}>
                          {RISK_LABEL[detail.risk_level] || detail.risk_level}
                        </span>
                      )}
                      {detail.auto_approved && <span className="chip ok">자동 승인</span>}
                      {detail.status === 'accepted' && !detail.auto_approved && detail.decided_by === 'user' && (
                        <span className="chip ok">직접 수락</span>
                      )}
                      {detail.user_modified && (
                        <span className="chip accent">
                          사용자 수정 반영 (+{detail.user_edit_stats?.added ?? 0}/-{detail.user_edit_stats?.removed ?? 0})
                        </span>
                      )}
                      <span className="chip ok">+{detail.stats.added}</span>
                      <span className="chip warn">-{detail.stats.removed}</span>
                      <button
                        className="chip"
                        title="이 노트를 에디터에서 열기"
                        onClick={() => {
                          openFile(detail.path);
                          setModal(null);
                        }}
                      >
                        <ExternalLink size={11} />
                        노트 열기
                      </button>
                    </div>
                    <div className="md-mode-seg" style={{ flexShrink: 0 }}>
                      <button className={`md-mode-btn ${view === 'diff' ? 'active' : ''}`} onClick={() => setView('diff')}>
                        {tx('변경점', 'Diff')}
                      </button>
                      <button className={`md-mode-btn ${view === 'preview' ? 'active' : ''}`} onClick={() => setView('preview')}>
                        {tx('미리보기', 'Preview')}
                      </button>
                      {detail.status === 'pending' && (
                        <button className={`md-mode-btn ${view === 'edit' ? 'active' : ''}`} onClick={() => setView('edit')}>
                          {tx('수정 후 반영', 'Edit')}{isUserEdited ? ' *' : ''}
                        </button>
                      )}
                      {detail.user_modified && (
                        <button className={`md-mode-btn ${view === 'user-diff' ? 'active' : ''}`} onClick={() => setView('user-diff')}>
                          {tx('AI 원안 ↔ 내 수정본', 'AI vs Edited')}
                        </button>
                      )}
                      <button className={`md-mode-btn ${view === 'proposed' ? 'active' : ''}`} onClick={() => setView('proposed')}>
                        {tx('제안 원문', 'Proposed')}
                      </button>
                      <button className={`md-mode-btn ${view === 'current' ? 'active' : ''}`} onClick={() => setView('current')}>
                        {tx('현재 원문', 'Current')}
                      </button>
                    </div>
                  </div>
                  {detail.risk_reasons && detail.risk_reasons.length > 0 && (
                    <div style={{ padding: '4px 12px', fontSize: 11.5, color: 'var(--text-muted)', background: 'var(--bg-secondary)', borderBottom: '1px solid var(--border-subtle)' }}>
                      위험도 판정: {detail.risk_reasons.join(' · ')}
                    </div>
                  )}
                </>
              )}

              {conflictMsg && detail?.status === 'pending' && (
                <div className="proposal-conflict-banner">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                    <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                    <span>{conflictMsg}</span>
                  </div>
                  <button
                    className="ui-btn"
                    style={{ borderColor: 'rgb(var(--color-orange-rgb))', color: 'rgb(var(--color-orange-rgb))' }}
                    disabled={submitting}
                    onClick={() => void handleAccept(true)}
                  >
                    강제 덮어쓰기 수락
                  </button>
                </div>
              )}

              <div style={{ flex: 1, overflow: 'auto', fontFamily: 'var(--font-mono)', fontSize: 12 }}>
                {loadingDetail && (
                  <div style={{ padding: 24, color: 'var(--text-faint)', textAlign: 'center' }}>변경점을 불러오는 중...</div>
                )}
                {!loadingDetail && !detail && (
                  <div style={{ padding: 32, color: 'var(--text-faint)', textAlign: 'center' }}>
                    왼쪽 목록에서 검수할 제안을 선택하세요.
                  </div>
                )}
                {!loadingDetail && detail && view === 'diff' && (
                  detail.diff_lines.length === 0 ? (
                    <div style={{ padding: 28, color: 'var(--text-faint)', textAlign: 'center' }}>
                      현재 본문과 변경된 줄이 없습니다.
                    </div>
                  ) : (
                    <div className="diff-table">
                      {detail.diff_lines.map((ln, idx) => (
                        <div key={idx} className={`diff-row ${ln.type}`}>
                          <span className="diff-ln">{ln.old_line ?? ''}</span>
                          <span className="diff-ln">{ln.new_line ?? ''}</span>
                          <span className="diff-sign">
                            {ln.type === 'add' ? '+' : ln.type === 'del' ? '-' : ln.type === 'hunk' ? '@' : ' '}
                          </span>
                          <span className="diff-code">{ln.text}</span>
                        </div>
                      ))}
                    </div>
                  )
                )}
                {!loadingDetail && detail && view === 'preview' && (
                  <div style={{ padding: '16px 22px', fontFamily: 'var(--font-ui)' }}>
                    <MarkdownReadingView body={(isUserEdited ? editableContent : detail.proposed_content).replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/, '')} />
                  </div>
                )}
                {!loadingDetail && detail && view === 'edit' && detail.status === 'pending' && (
                  <textarea
                    className="ui-input"
                    style={{
                      width: '100%',
                      height: '100%',
                      minHeight: 340,
                      border: 'none',
                      borderRadius: 0,
                      padding: 14,
                      fontFamily: 'var(--font-mono)',
                      fontSize: 12,
                      lineHeight: 1.55,
                      resize: 'none',
                      background: 'var(--bg-primary)',
                    }}
                    value={editableContent}
                    onChange={(e) => setEditableContent(e.target.value)}
                  />
                )}
                {!loadingDetail && detail && view === 'user-diff' && (
                  !detail.user_edit_diff_lines || detail.user_edit_diff_lines.length === 0 ? (
                    <div style={{ padding: 28, color: 'var(--text-faint)', textAlign: 'center' }}>
                      AI 제안 원안과 최종 반영본 사이에 차이가 없습니다.
                    </div>
                  ) : (
                    <div className="diff-table">
                      {detail.user_edit_diff_lines.map((ln, idx) => (
                        <div key={idx} className={`diff-row ${ln.type}`}>
                          <span className="diff-ln">{ln.old_line ?? ''}</span>
                          <span className="diff-ln">{ln.new_line ?? ''}</span>
                          <span className="diff-sign">
                            {ln.type === 'add' ? '+' : ln.type === 'del' ? '-' : ln.type === 'hunk' ? '@' : ' '}
                          </span>
                          <span className="diff-code">{ln.text}</span>
                        </div>
                      ))}
                    </div>
                  )
                )}
                {!loadingDetail && detail && view === 'proposed' && (
                  <pre style={{ padding: 14, whiteSpace: 'pre-wrap', lineHeight: 1.55, color: 'var(--text-normal)' }}>
                    {detail.proposed_content}
                  </pre>
                )}
                {!loadingDetail && detail && view === 'current' && (
                  <pre style={{ padding: 14, whiteSpace: 'pre-wrap', lineHeight: 1.55, color: 'var(--text-normal)' }}>
                    {detail.base_content}
                  </pre>
                )}
              </div>

              {detail && (
                <div style={{ padding: '10px 14px', borderTop: '1px solid var(--border-subtle)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, background: 'var(--bg-secondary)' }}>
                  {detail.status === 'pending' ? (
                    <>
                      <input
                        className="ui-input"
                        style={{ maxWidth: 360, fontSize: 12, padding: '5px 8px' }}
                        placeholder="판단 메모 (수락·수정·거절 사유, 선택)..."
                        value={rejectNote}
                        onChange={(e) => setRejectNote(e.target.value)}
                      />
                      <div style={{ display: 'flex', gap: 8, flexShrink: 0 }}>
                        <button className="ui-btn" disabled={submitting} onClick={() => void handleReject()}>
                          거절
                        </button>
                        <button className="ui-btn primary" disabled={submitting} onClick={() => void handleAccept(false)}>
                          <Check size={14} />
                          {isUserEdited ? '수정본 적용' : '수락 및 적용'}
                        </button>
                      </div>
                    </>
                  ) : (
                    <>
                      <span style={{ fontSize: 12, color: 'var(--text-faint)' }}>
                        상태: {STATUS_LABEL[detail.status]}
                        {detail.decided_by ? ` (${detail.decided_by === 'auto' ? '자동' : '직접'})` : ''}
                        {detail.user_modified ? ` · 수정 반영 +${detail.user_edit_stats?.added ?? 0}/-${detail.user_edit_stats?.removed ?? 0}` : ''}
                        {detail.resolution_note ? ` · ${detail.resolution_note}` : ''}
                      </span>
                      <button className="ui-btn" onClick={() => setModal(null)}>닫기</button>
                    </>
                  )}
                </div>
              )}
            </div>
          </div>
        ) : section === 'exams' ? (
          <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 440, overflow: 'hidden', padding: 14, gap: 12 }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', justifyContent: 'space-between' }}>
              <div className="md-mode-seg">
                {examFilterTabs.map((t) => (
                  <button
                    key={t.id}
                    className={`md-mode-btn ${examFilter === t.id ? 'active' : ''}`}
                    onClick={() => setExamFilter(t.id)}
                  >
                    {t.label}
                  </button>
                ))}
              </div>
              <button className="ui-btn" disabled={examBusy} onClick={() => void handleExamScan()}>
                <RefreshCw size={13} />
                inbox/exam 스캔
              </button>
            </div>

            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <input
                ref={examFileInputRef}
                type="file"
                accept=".pdf,.png,.jpg,.jpeg,.webp"
                style={{ display: 'none' }}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  e.target.value = '';
                  void handleExamFileUploaded(f);
                }}
              />
              <button
                className="ui-btn primary"
                disabled={examBusy}
                onClick={() => void handleExamPickFile()}
                style={{ flexShrink: 0 }}
              >
                <FolderOpen size={14} />
                파일 선택…
              </button>
              <input
                className="ui-input"
                placeholder="inbox/exam 내부 파일 경로 입력"
                value={examPathInput}
                onChange={(e) => setExamPathInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && void handleExamSubmitAndAnalyze()}
              />
              <button
                className="ui-btn"
                disabled={examBusy || !examPathInput.trim()}
                onClick={() => void handleExamSubmitAndAnalyze()}
              >
                <FileSearch size={14} />
                분석
              </button>
            </div>
            {examBusy && (
              <div className="busy-banner">
                <Loader2 size={14} className="spin" />
                <span>{tx('시험지 파일을 분석·압축하는 중입니다… 큰 파일은 최대 30초 정도 소요될 수 있습니다.', 'Analyzing and compressing exam file… This may take up to 30 seconds.')}</span>
              </div>
            )}
            {examInboxDir && (
              <div style={{ fontSize: 11.5, color: 'var(--text-faint)' }}>
                {tx('감시 폴더', 'Watch folder')}: `{examInboxDir}\exam`
              </div>
            )}

            <div style={{ flex: 1, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 8 }}>
              {examItems.length === 0 && (
                <div className="insp-card" style={{ cursor: 'default', textAlign: 'center', color: 'var(--text-faint)', padding: 24 }}>
                  등록된 시험지 항목이 없습니다. 파일을 `inbox/exam/`에 넣거나 위 입력창으로 투입하세요.
                </div>
              )}
              {examItems.map((item) => {
                const origKb = item.original_bytes ? (item.original_bytes / 1024).toFixed(1) : '';
                const compKb = item.compressed_bytes ? (item.compressed_bytes / 1024).toFixed(1) : '';
                return (
                  <div
                    key={item.id}
                    className="insp-card"
                    style={{ cursor: 'default', display: 'flex', flexDirection: 'column', gap: 8 }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                        <strong style={{ fontSize: 13, color: 'var(--text-bright)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {item.filename}
                        </strong>
                        <span className={`chip ${EXAM_STATUS_CLASS[item.status] || ''}`}>
                          {EXAM_STATUS_LABEL[item.status] || item.status}
                        </span>
                        {item.analysis_mode && (
                          <span className="chip" title={item.analysis_mode}>
                            {item.analysis_mode === 'structured-draft' ? tx('초안 추출', 'Draft') : item.analysis_mode === 'cli' ? tx('AI 분석', 'AI') : item.analysis_mode}
                          </span>
                        )}
                      </div>
                      <span style={{ fontSize: 11, color: 'var(--text-faint)', flexShrink: 0 }}>
                        {item.updated_at.replace('T', ' ').slice(0, 16)}
                      </span>
                    </div>

                    <div style={{ fontSize: 12, color: 'var(--text-muted)', display: 'flex', flexWrap: 'wrap', gap: 10 }}>
                      {item.page_count ? <span>페이지: {item.page_count}p</span> : null}
                      {origKb && compKb ? (
                        <span>
                          압축: {origKb} KB → {compKb} KB ({item.saved_percent !== undefined ? `${item.saved_percent >= 0 ? '-' : '+'}${Math.abs(item.saved_percent).toFixed(1)}%` : ''})
                        </span>
                      ) : (
                        <span>크기: {(item.size / 1024).toFixed(1)} KB</span>
                      )}
                      {item.output_note_path && <span>노트: {item.output_note_path}</span>}
                    </div>
                    {item.status === 'error' && item.last_error && (
                      <div style={{ fontSize: 11.5, color: '#f87171' }}>오류: {item.last_error}</div>
                    )}

                    <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', flexWrap: 'wrap' }}>
                      {(item.status === 'queued' || item.status === 'error') && (
                        <button
                          className="ui-btn primary"
                          disabled={examBusy}
                          onClick={() => void handleExamAnalyzeItem(item)}
                        >
                          <FileSearch size={13} />
                          {item.status === 'error' ? '재시도' : '지금 분석'}
                        </button>
                      )}
                      {item.compressed_pdf_path && item.output_note_path && (
                        <button
                          className="ui-btn"
                          onClick={() => {
                            openSplitPair(item.compressed_pdf_path, item.output_note_path);
                            setModal(null);
                          }}
                        >
                          <Columns2 size={13} />
                          원본 PDF | 분석 노트 좌우 대조
                        </button>
                      )}
                      {item.status === 'review_needed' && (
                        <button
                          className="ui-btn primary"
                          disabled={examBusy}
                          onClick={() => void handleExamApprove(item)}
                        >
                          <Check size={13} />
                          검수 승인 (확정)
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', flex: 1, minHeight: 440, overflow: 'hidden', padding: 14, gap: 12 }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', justifyContent: 'space-between' }}>
              <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                <span className={`chip ${officeHealth?.libreoffice_available ? 'ok' : ''}`}>
                  {officeHealth?.libreoffice_available ? 'LibreOffice PDF 캐시 가능' : '마크다운 변환 전용'}
                </span>
                <select
                  className="ui-input kanban-filter"
                  value={officeCategory}
                  onChange={(e) => setOfficeCategory(e.target.value)}
                  title="변환 노트 저장 카테고리"
                >
                  {officeCategories.map((c) => <option key={c} value={c}>{c}/</option>)}
                </select>
              </div>
              <button className="ui-btn" disabled={officeBusy} onClick={() => void handleOfficeScan()}>
                <RefreshCw size={13} />
                inbox/office 스캔
              </button>
            </div>

            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <input
                ref={officeFileInputRef}
                type="file"
                accept=".hwpx,.hwp,.docx,.pptx,.xlsx,.csv"
                style={{ display: 'none' }}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  e.target.value = '';
                  void handleOfficeFileUploaded(f);
                }}
              />
              <button
                className="ui-btn primary"
                disabled={officeBusy}
                onClick={() => void handleOfficePickFile()}
                style={{ flexShrink: 0 }}
              >
                <FolderOpen size={14} />
                파일 선택…
              </button>
              <input
                className="ui-input"
                placeholder="inbox/office 내부 파일 경로 입력"
                value={officePathInput}
                onChange={(e) => setOfficePathInput(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && void handleOfficeSubmitAndConvert()}
              />
              <button
                className="ui-btn"
                disabled={officeBusy || !officePathInput.trim()}
                onClick={() => void handleOfficeSubmitAndConvert()}
              >
                <FileOutput size={14} />
                변환
              </button>
            </div>
            {officeBusy && (
              <div className="busy-banner">
                <Loader2 size={14} className="spin" />
                <span>{tx('문서를 마크다운으로 변환하는 중입니다… 큰 문서나 PDF 생성 시 최대 45초 소요될 수 있습니다.', 'Converting document to Markdown… This may take up to 45 seconds.')}</span>
              </div>
            )}
            {officeHealth?.inbox_dir && (
              <div style={{ fontSize: 11.5, color: 'var(--text-faint)' }}>
                {tx('감시 폴더', 'Watch folder')}: `{officeHealth.inbox_dir}`
              </div>
            )}

            <div style={{ flex: 1, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 8 }}>
              {officeItems.length === 0 && (
                <div className="insp-card" style={{ cursor: 'default', textAlign: 'center', color: 'var(--text-faint)', padding: 24 }}>
                  등록된 문서가 없습니다. HWP/HWPX/DOCX/PPTX/XLSX/CSV 파일을 `inbox/office/`에 넣거나 위 입력창으로 투입하세요.
                </div>
              )}
              {officeItems.map((item) => (
                <div
                  key={item.id}
                  className="insp-card"
                  style={{ cursor: 'default', display: 'flex', flexDirection: 'column', gap: 8 }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                      <strong style={{ fontSize: 13, color: 'var(--text-bright)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {item.filename}
                      </strong>
                      {item.source_format && <span className="chip accent">{item.source_format}</span>}
                      <span className={`chip ${item.status === 'converted' ? 'ok' : 'warn'}`}>
                        {item.status === 'converted' ? '변환 완료' : item.status === 'error' ? '오류' : '변환 대기'}
                      </span>
                    </div>
                    <span style={{ fontSize: 11, color: 'var(--text-faint)', flexShrink: 0 }}>
                      {item.updated_at.replace('T', ' ').slice(0, 16)}
                    </span>
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--text-muted)', display: 'flex', flexWrap: 'wrap', gap: 10 }}>
                    {typeof item.char_count === 'number' && <span>추출 {item.char_count.toLocaleString()}자</span>}
                    {item.output_note_path && <span>노트: {item.output_note_path}</span>}
                  </div>
                  {item.status === 'error' && item.last_error && (
                    <div style={{ fontSize: 11.5, color: '#f87171' }}>오류: {item.last_error}</div>
                  )}
                  <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', flexWrap: 'wrap' }}>
                    {item.status !== 'converted' && (
                      <button className="ui-btn primary" disabled={officeBusy} onClick={() => void handleOfficeConvertItem(item)}>
                        <FileOutput size={13} />
                        {item.status === 'error' ? '재시도' : '지금 변환'}
                      </button>
                    )}
                    {item.output_note_path && (
                      <button
                        className="ui-btn primary"
                        onClick={() => {
                          openFile(item.output_note_path);
                          setModal(null);
                        }}
                      >
                        <ExternalLink size={13} />
                        노트 열기
                      </button>
                    )}
                    {item.compressed_pdf_path && item.output_note_path && (
                      <button
                        className="ui-btn"
                        onClick={() => {
                          openSplitPair(item.compressed_pdf_path, item.output_note_path);
                          setModal(null);
                        }}
                      >
                        <Columns2 size={13} />
                        PDF | 마크다운 좌우 대조
                      </button>
                    )}
                    {item.inbox_path && (
                      <button className="ui-btn" onClick={() => void handleOpenOriginalApp(item.inbox_path)}>
                        원본 기본 앱으로 열기
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
