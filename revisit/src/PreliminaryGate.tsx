import { ReactNode, useEffect, useState, useRef } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router';
import { getAuth } from 'firebase/auth';
import { doc, getFirestore, runTransaction } from 'firebase/firestore';
import { useAuth } from './store/hooks/useAuth';

export let preliminaryInvitation: { token: string; condition: string } | null = null;
export function PreliminaryGate({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const { search } = useLocation();
  const navigate = useNavigate();
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const { studyId } = useParams();
  const token = new URLSearchParams(search).get('invite');
  const canonicalSearch = token ? `?invite=${encodeURIComponent(token)}` : '';
  const [ready, setReady] = useState(false);
  const [message, setMessage] = useState('Preparing your survey…');
  useEffect(() => {
    let cancelled = false;
    setReady(false);
    preliminaryInvitation = null;
    if (!token || !/^[a-f0-9]{48}$/.test(token)) {
      setMessage('Please use the personal invitation link you received.');
      return undefined;
    }
    if (search !== canonicalSearch) { navigateRef.current({ search: canonicalSearch }, { replace: true }); return undefined; }
    if (user.determiningStatus || !user.user?.uid) return undefined;
    const current = getAuth().currentUser;
    if (!current) return undefined;
    const invitationRef = doc(getFirestore(), 'preliminary-invites', token);
    runTransaction(getFirestore(), async (transaction) => {
      const snapshot = await transaction.get(invitationRef);
      if (!snapshot.exists()) throw new Error('Invalid invitation');
      const invitation = snapshot.data();
      if ((invitation.studyId || "prelim") !== studyId) throw new Error("Wrong study");
      const allowedUids: string[] = invitation.allowedUids || [];
      if (!allowedUids.includes(current.uid)) transaction.update(invitationRef, { allowedUids: [...allowedUids, current.uid] });
      return invitation.conditions[0] as string;
    }).then((condition) => {
      if (!cancelled) { preliminaryInvitation = { token, condition }; setReady(true); }
    }).catch(() => {
      if (!cancelled) setMessage('We could not open this invitation. Please check that you copied the complete link and try again.');
    });
    return () => { cancelled = true; };
  }, [user.user?.uid, user.determiningStatus, search, token, canonicalSearch, studyId]);
  return ready && search === canonicalSearch ? children : <main style={{ maxWidth: 640, margin: '15vh auto', padding: 24 }}><h1>Genomics Visualization Feedback</h1><p>{message}</p></main>;
}
