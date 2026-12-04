"""Evaluation orchestration service."""
from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from ..core.scoring import ScoringEngine, ProfileSnapshot, JobSnapshot
from ..models.evaluation import Evaluation
from ..models.job import Job
from ..models.profile import Profile

__all__ = ["EvaluationService"]


class EvaluationService:
    """Orchestrate the job evaluation workflow.

    Fetches a job and profile from the database, converts them to
    plain-data snapshots for the :class:`ScoringEngine`, persists the
    result, and marks the job with the appropriate status:
    ``scored``, ``expired``, or ``fetch_failed``.
    """

    def __init__(self, db: Session):
        self.db = db
        self.engine = ScoringEngine()

    @staticmethod
    def _is_deadline_passed(job: Job) -> bool:
        """Check if the job's deadline has passed.

        Returns True if the job has a deadline date that is before today.
        Jobs with no deadline are not considered expired.
        """
        if job.deadline is None:
            return False
        today = date.today()
        return job.deadline < today

    @staticmethod
    def _status_for_job(job: Job) -> str:
        """Determine the appropriate status for a job based on its deadline.

        - If the job has a deadline and it has passed → "expired"
        - Otherwise → "scored" (the evaluation result status)
        """
        if EvaluationService._is_deadline_passed(job):
            return "expired"
        return "scored"

    def evaluate_job(
        self, job_id: str, profile_id: Optional[str] = None
    ) -> Evaluation:
        """Evaluate *job_id* against *profile_id* (or the default profile).

        Raises :class:`ValueError` if the job or profile cannot be found.
        The job status is set to ``scored`` or ``expired`` based on deadline.
        """
        job = self.db.get(Job, job_id)
        if not job:
            raise ValueError("Job not found")

        if profile_id:
            profile = self.db.get(Profile, profile_id)
        else:
            profile = (
                self.db.query(Profile)
                .filter(Profile.is_default.is_(True))
                .first()
            )

        if not profile:
            raise ValueError("No profile found")

        # Determine status based on deadline
        determined_status = self._status_for_job(job)

        result = self.engine.evaluate(
            ProfileSnapshot(
                skills=profile.skills,
                experience_years=profile.experience_years,
                experience_level=profile.experience_level,
                preferred_locations=profile.preferred_locations,
                role_types=profile.role_types,
                dealbreakers=profile.dealbreakers,
                remote_preference=profile.remote_preference,
            ),
            JobSnapshot(
                title=job.title,
                company=job.company,
                location=job.location,
                description=job.description,
                requirements=job.requirements,
                extracted_skills=job.extracted_skills,
                experience_required=job.experience_required,
            ),
        )

        evaluation = Evaluation(
            job_id=job_id,
            profile_id=profile.id,
            overall_score=result.overall_score,
            dimension_scores=result.dimension_scores,
            dealbreaker_hits=result.dealbreaker_hits,
            skill_overlap=result.skill_overlap,
            skill_match_ratio=result.skill_match_ratio,
            explanation=result.explanation,
        )
        self.db.add(evaluation)
        job.status = determined_status
        self.db.commit()
        self.db.refresh(evaluation)
        return evaluation

    def evaluate_all_new_jobs(
        self, profile_id: Optional[str] = None
    ) -> list[Evaluation]:
        """Evaluate all jobs with status ``new`` against a profile.

        Returns the list of created evaluations. Jobs with passed deadlines
        are marked ``expired`` instead of ``scored``.
        """
        if profile_id:
            profile = self.db.get(Profile, profile_id)
        else:
            profile = (
                self.db.query(Profile)
                .filter(Profile.is_default.is_(True))
                .first()
            )

        if not profile:
            raise ValueError("No profile found")

        new_jobs = self.db.query(Job).filter(Job.status == "new").all()
        if not new_jobs:
            return []

        profile_snapshot = ProfileSnapshot(
            skills=profile.skills,
            experience_years=profile.experience_years,
            experience_level=profile.experience_level,
            preferred_locations=profile.preferred_locations,
            role_types=profile.role_types,
            dealbreakers=profile.dealbreakers,
            remote_preference=profile.remote_preference,
        )

        evaluations = []
        for job in new_jobs:
            determined_status = self._status_for_job(job)

            result = self.engine.evaluate(
                profile_snapshot,
                JobSnapshot(
                    title=job.title,
                    company=job.company,
                    location=job.location,
                    description=job.description,
                    requirements=job.requirements,
                    extracted_skills=job.extracted_skills,
                    experience_required=job.experience_required,
                ),
            )

            evaluation = Evaluation(
                job_id=job.id,
                profile_id=profile.id,
                overall_score=result.overall_score,
                dimension_scores=result.dimension_scores,
                dealbreaker_hits=result.dealbreaker_hits,
                skill_overlap=result.skill_overlap,
                skill_match_ratio=result.skill_match_ratio,
                explanation=result.explanation,
            )
            self.db.add(evaluation)
            job.status = determined_status
            evaluations.append(evaluation)

        self.db.commit()
        for eval in evaluations:
            self.db.refresh(eval)
        return evaluations

    def mark_fetch_failed(self, job_id: str) -> Job:
        """Mark a job as ``fetch_failed`` so it remains eligible for retry.

        Unlike ``expired`` jobs, ``fetch_failed`` jobs are not blocked from
        re-evaluation. This is used when a job fetch from an external source
        fails (e.g., network error, API timeout).
        """
        job = self.db.get(Job, job_id)
        if not job:
            raise ValueError("Job not found")
        job.status = "fetch_failed"
        self.db.commit()
        self.db.refresh(job)
        return job

    def get_unassessed_fetch_failed(self) -> list[Job]:
        """Return unassessed fetch_failed jobs (jobs eligible for retry).

        These are jobs with status ``fetch_failed`` that have not yet been
        re-assessed. A report step (e.g. "Step 5") can use this to list them
        separately from expired jobs.
        """
        return (
            self.db.query(Job)
            .filter(Job.status == "fetch_failed")
            .all()
        )

    def get_ranking(
        self, limit: int = 50, min_score: Optional[float] = None
    ):
        """Return (Evaluation, Job) tuples sorted by score descending.

        Only jobs with status ``scored`` are included. ``expired`` and
        ``fetch_failed`` jobs are excluded from the ranking.
        """
        query = (
            self.db.query(Evaluation, Job)
            .join(Job, Evaluation.job_id == Job.id)
            .filter(Job.status == "scored")
        )
        if min_score is not None:
            query = query.filter(Evaluation.overall_score >= min_score)
        return query.order_by(Evaluation.overall_score.desc()).limit(limit).all()
