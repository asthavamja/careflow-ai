ALTER TABLE careflow.eval_cases
    DROP CONSTRAINT IF EXISTS eval_cases_case_type_check;

ALTER TABLE careflow.eval_cases
    ADD CONSTRAINT eval_cases_case_type_check
    CHECK (
        case_type IN (
            'intake',
            'routing',
            'urgent',
            'duplicate',
            'request_type',
            'clear_booking',
            'borderline',
            'registration',
            'cancel_reschedule',
            'documents',
            'unclear',
            'symptoms_only',
            'injection',
            'vague_time',
            'typos_mixed'
        )
    );
