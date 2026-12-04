// MomenTUM test mode (frontend/site/demo.js): a fake backend so every step can be clicked through without a server.
// Activate with window.MOMENTUM_DEMO = true before main.js, the URL hash #demo, or ?demo=1.
// Trimmed REAL responses from the offline dev server (sessions -> confirm-io -> checkout -> sandbox-confirm -> start -> SSE -> deploy).
const SESSION_FIXTURE = {"session_id":"sess_e7d4f4eda9","status":"awaiting_io_confirmation","created_at":"2026-12-04T10:06:41Z","updated_at":"2026-12-04T10:06:41Z","request":{"prompt":"Sort our support tickets by urgency and route them to the right team.","budget_usd":100,"usage":{"inference_budget_usd_per_month":null,"requests_per_day":5000,"request_shape":"structured_json","avg_input_tokens":350,"avg_output_tokens":150,"latency_target_ms":800,"own_compute_notes":"None — host on Verda"},"seed_data":null,"seed_data_format":"auto","location_code":"FIN-01"},"task_spec":{"title":"Sort Our Support Tickets Urgency SLM","slug":"sort-our-support-tickets","task_type":"classification","domain":"Support & Triage Operations","system_prompt":"You are a fine-tuned Small Language Model specialized in Support & Triage Operations. Respond ONLY with a compact valid JSON object matching the confirmed schema.","output_format":"json","eval_metric":"json_schema_accuracy","search_queries":["Support & Triage Operations real world examples edge cases","Sort our support tickets taxonomy guidelines","Support & Triage Operations benchmark dataset examples"],"hf_queries":["support & triage operations","classification"],"success_criteria":"Reach >=88% held-out accuracy on Support & Triage Operations with strict json compliance.","target_labels":["billing","technical_bug","security","feature_request"],"target_accuracy":0.88},"seed_audit":{"total_rows":0,"clean_rows":0,"duplicate_rows":0,"json_valid_pct":100,"is_sufficient":false,"sufficient_threshold":50,"detected_format":"none","quality_summary":"No seed dataset uploaded — will curate real domain data via Keenable + Hugging Face."},"clarifying_questions":["Are there specific edge cases or strict refusal/fallback labels we must enforce for Support & Triage Operations?","With ~5,000 req/day and a 800ms latency target, do you prefer ultra-low latency (0.5B–1.5B) or maximum reasoning accuracy (3B–7B)?"],"sample_io_pairs":[{"id":"ex_1","input_text":"Standard Support & Triage Operations request: customer needs immediate help with billing workflow.","output_text":"{\"category\": \"billing\", \"priority\": \"normal\", \"action\": \"Route to billing queue\", \"confidence\": 0.94}","rationale":"Covers core happy-path formatting."},{"id":"ex_2","input_text":"Urgent escalation in Support & Triage Operations: unexpected failure affecting production SLA.","output_text":"{\"category\": \"technical_bug\", \"priority\": \"high\", \"action\": \"Route to technical_bug queue\", \"confidence\": 0.94}","rationale":"Tests high-priority detection & escalation."},{"id":"ex_3","input_text":"Ambiguous edge case combining billing and feature_request requirements in one message.","output_text":"{\"category\": \"feature_request\", \"priority\": \"normal\", \"action\": \"Route to feature_request queue\", \"confidence\": 0.94}","rationale":"Verifies disambiguation on multi-intent input."}],"io_confirmed":false,"messages":[{"role":"user","content":"Sort our support tickets by urgency and route them to the right team.","timestamp":"2026-12-04T10:06:41Z"},{"role":"assistant","content":"I've analyzed your request for **Sort Our Support Tickets Urgency SLM** (budget cap **$100.00**, ~5,000 req/day). No seed dataset uploaded — will curate real domain data via Keenable + Hugging Face.\n\nBefore I price out your 3 Verda fine-tuning options, please review the **3 proposed Sample Input → Output pairs** below and let me know if anything about the fields, tone, or edge cases should change — or click **Confirm Sample I/O Format** to generate your 3 options.","timestamp":"2026-12-04T10:06:41Z"}],"options":[],"selected_option_id":null,"checkout_id":null,"checkout_url":null,"checkout_product_id":null,"checkout_status":"none","creem_mode":null,"creem_split_id":null,"subscription_checkout_id":null,"subscription_checkout_url":null,"subscription_product_id":null,"subscription_id":null,"subscription_status":"none","subscription_monthly_usd":0,"subscription_split_id":null,"run_id":null,"delivery_mode":null,"subscription_creem_mode":null,"subscription_request_limit":null,"hosting_customer_id":null};
const CONFIRM_MESSAGES = [{"role":"user","content":"Confirmed — the sample Input -> Output format looks great. Please generate my 3 priced Verda fine-tuning options.","timestamp":"2026-12-04T10:06:41Z"},{"role":"assistant","content":"Sample Input → Output format locked in! I've configured **3 Verda fine-tuning options** below (each at one fixed upfront price). Select an option to pay via CREEM & launch training, or ask me to adjust any constraint.","timestamp":"2026-12-04T10:06:41Z"}];
const OPTIONS_FIXTURE = [{"option_id":"lean","label":"Small","recommended":false,"model_id":"Qwen/Qwen2.5-0.5B-Instruct","model_params_b":0.5,"training_gpu":"A100_40GB","training_gpu_instance_type":"1A100.40S.22V","use_spot_for_pilot":true,"serving_gpu":"L40S","pilot_runs":0,"estimated_duration_minutes":14,"data_strategy":"Curate real domain examples from Keenable Search/Fetch + public Hugging Face datasets","expected_accuracy_range":"82% – 88%","tradeoffs":"Lowest cost & fastest inference (<180ms); skips exploration pilot and may miss subtle multi-step reasoning.","pricing":{"verda_training_usd":0.6,"keenable_data_usd":0.65,"kimi_agent_usd":0.15,"boat_hosting_usd":0.25,"base_cogs_usd":1.4,"platform_margin_pct":35,"platform_margin_usd":0.49,"creem_fee_usd":0.51,"creem_split_fee_usd":0.05,"fixed_customer_price_usd":50,"estimated_monthly_inference_usd":25.09,"monthly_subscription_price_usd":42.16,"monthly_inference_notes":"~150,000 req/mo (150 out tok/req) on Verda L40S ($2.29/hr, scale-to-zero).","upfront_split":{"verda_account":"settlements@verda.com","verda_amount_usd":0.75,"verda_pct":35,"boat_account":"settlements@boat.dev","boat_amount_usd":0.26,"boat_pct":12,"us_account":"VerdaForge (Merchant)","us_amount_usd":1.13,"us_pct":53,"creem_fee_usd":0.51,"creem_split_fee_usd":0.05,"creem_split_id":null},"monthly_split":{"verda_account":"settlements@verda.com","verda_amount_usd":25.14,"verda_pct":64,"boat_account":"settlements@boat.dev","boat_amount_usd":3.93,"boat_pct":10,"us_account":"VerdaForge (Merchant)","us_amount_usd":10.21,"us_pct":26,"creem_fee_usd":2.04,"creem_split_fee_usd":0.84,"creem_split_id":null}},"hyperparams":{"lora_r":16,"lora_alpha":32,"lora_dropout":0.05,"learning_rate":0.0002,"epochs":3,"batch_size":4,"grad_accum_steps":4,"max_seq_len":2048,"warmup_ratio":0.06,"weight_decay":0.01,"quantization":"4bit-nf4","lr_scheduler":"cosine","eval_steps":10},"request_price_usd":0.001,"target_dataset_examples":96,"max_device_batch_size":8},{"option_id":"balanced","label":"Medium","recommended":true,"model_id":"Qwen/Qwen2.5-3B-Instruct","model_params_b":3.1,"training_gpu":"A100_40GB","training_gpu_instance_type":"1A100.40S.22V","use_spot_for_pilot":true,"serving_gpu":"L40S","pilot_runs":1,"estimated_duration_minutes":26,"data_strategy":"Curate real domain examples from Keenable Search/Fetch + public Hugging Face datasets","expected_accuracy_range":"88% – 93%","tradeoffs":"Best accuracy-per-dollar: runs a quick Verda Spot pilot + full QLoRA run with Kimi early-stopping supervision.","pricing":{"verda_training_usd":1.06,"keenable_data_usd":0.65,"kimi_agent_usd":0.28,"boat_hosting_usd":0.25,"base_cogs_usd":1.99,"platform_margin_pct":35,"platform_margin_usd":0.7,"creem_fee_usd":0.54,"creem_split_fee_usd":0.07,"fixed_customer_price_usd":100,"estimated_monthly_inference_usd":51.12,"monthly_subscription_price_usd":79.5,"monthly_inference_notes":"~150,000 req/mo (150 out tok/req) on Verda L40S ($2.29/hr, scale-to-zero).","upfront_split":{"verda_account":"settlements@verda.com","verda_amount_usd":1.35,"verda_pct":46,"boat_account":"settlements@boat.dev","boat_amount_usd":0.26,"boat_pct":9,"us_account":"VerdaForge (Merchant)","us_amount_usd":1.33,"us_pct":45,"creem_fee_usd":0.54,"creem_split_fee_usd":0.07,"creem_split_id":null},"monthly_split":{"verda_account":"settlements@verda.com","verda_amount_usd":51.34,"verda_pct":69,"boat_account":"settlements@boat.dev","boat_amount_usd":3.72,"boat_pct":5,"us_account":"VerdaForge (Merchant)","us_amount_usd":19.35,"us_pct":26,"creem_fee_usd":3.5,"creem_split_fee_usd":1.59,"creem_split_id":null}},"hyperparams":{"lora_r":32,"lora_alpha":64,"lora_dropout":0.05,"learning_rate":0.00015,"epochs":3,"batch_size":4,"grad_accum_steps":4,"max_seq_len":2048,"warmup_ratio":0.06,"weight_decay":0.01,"quantization":"4bit-nf4","lr_scheduler":"cosine","eval_steps":10},"request_price_usd":0.002,"target_dataset_examples":96,"max_device_batch_size":8},{"option_id":"max_accuracy","label":"Big","recommended":false,"model_id":"Qwen/Qwen2.5-7B-Instruct","model_params_b":7.6,"training_gpu":"A100_80GB","training_gpu_instance_type":"1A100.22V","use_spot_for_pilot":true,"serving_gpu":"L40S","pilot_runs":1,"estimated_duration_minutes":42,"data_strategy":"Curate real domain examples from Keenable Search/Fetch + public Hugging Face datasets","expected_accuracy_range":"92% – 96%","tradeoffs":"Highest reasoning & edge-case fidelity on Verda A100 80GB; higher training time and slightly slower inference latency.","pricing":{"verda_training_usd":2.76,"keenable_data_usd":0.65,"kimi_agent_usd":0.45,"boat_hosting_usd":0.25,"base_cogs_usd":3.86,"platform_margin_pct":35,"platform_margin_usd":1.35,"creem_fee_usd":0.64,"creem_split_fee_usd":0.12,"fixed_customer_price_usd":200,"estimated_monthly_inference_usd":78.86,"monthly_subscription_price_usd":119.3,"monthly_inference_notes":"~150,000 req/mo (150 out tok/req) on Verda L40S ($2.29/hr, scale-to-zero).","upfront_split":{"verda_account":"settlements@verda.com","verda_amount_usd":3.23,"verda_pct":59,"boat_account":"settlements@boat.dev","boat_amount_usd":0.27,"boat_pct":5,"us_account":"VerdaForge (Merchant)","us_amount_usd":1.97,"us_pct":36,"creem_fee_usd":0.64,"creem_split_fee_usd":0.12,"creem_split_id":null},"monthly_split":{"verda_account":"settlements@verda.com","verda_amount_usd":78.3,"verda_pct":70,"boat_account":"settlements@boat.dev","boat_amount_usd":4.47,"boat_pct":4,"us_account":"VerdaForge (Merchant)","us_amount_usd":29.09,"us_pct":26,"creem_fee_usd":5.05,"creem_split_fee_usd":2.39,"creem_split_id":null}},"hyperparams":{"lora_r":32,"lora_alpha":64,"lora_dropout":0.05,"learning_rate":0.0001,"epochs":4,"batch_size":4,"grad_accum_steps":4,"max_seq_len":2048,"warmup_ratio":0.06,"weight_decay":0.01,"quantization":"4bit-nf4","lr_scheduler":"cosine","eval_steps":10},"request_price_usd":0.004,"target_dataset_examples":96,"max_device_batch_size":8}];
const RUN_FIXTURE = {"run_id":"run_1d874de305","session_id":"sess_e7d4f4eda9","worker_token":"test-mode-token","status":"completed","created_at":"2026-12-04T10:06:41Z","completed_at":"2026-12-04T10:07:10Z","error_message":null,"task_spec":null,"selected_option":null,"sfs_output_dir":"/mnt/one/verdaforge/run_1d874de305","progress":{"stage":"completed","status_text":"Fine-tuning complete on Verda A100_40GB! Weights ready to download or deploy.","progress_pct":100.0,"eta_seconds":0,"elapsed_seconds":29},"dataset":null,"attempts":[{"attempt_number":1,"phase":"final","model_id":"Qwen/Qwen2.5-3B-Instruct","gpu_code":"A100_40GB","instance_type":"1A100.40S.22V","is_spot":true,"verda_instance_id":"d2fd3f59-213d-43c9-b07a-b8fed74c9af4","verda_script_id":"f3ca6b7a-6e45-432c-956a-03e982f80852","hyperparams":{"lora_r":32,"lora_alpha":64,"lora_dropout":0.05,"learning_rate":0.00015,"epochs":3,"batch_size":4,"grad_accum_steps":4,"max_seq_len":2048,"warmup_ratio":0.06,"weight_decay":0.01,"quantization":"4bit-nf4","lr_scheduler":"cosine","eval_steps":10},"status":"completed","stop_reason":"stop_early_success","duration_sec":216.0,"accrued_verda_usd":0.053,"final_train_loss":0.35,"final_eval_loss":0.3966,"final_eval_accuracy":0.8946,"loss_curve":[]}],"kimi_decisions":[{"timestamp":"2026-12-04T10:07:10Z","stage":"step_60","action":"stop_early_success","reasoning":"Validation accuracy (89.5%) reached target (88%). Stopping early to preserve best weights and Verda GPU margin."}],"total_accrued_verda_usd":0.053,"total_kimi_usd":0.0,"early_stop_savings_usd":1.01,"final_accuracy":0.8946,"reused_warm_gpu":false,"sfs_synced":true,"artifact_ready":true,"artifact_files":["adapter/adapter_config.json","adapter/adapter_model.safetensors","adapter/tokenizer_config.json","train_slm.py","MODEL_CARD.md","dataset/train.jsonl","dataset/val.jsonl"],"artifact_size_bytes":187534,"deployment":null};
const DATASET_FIXTURE = {"total_samples":38,"train_count":30,"val_count":8,"provenance":{"user_seed_count":0,"keenable_real_count":8,"hf_real_count":30,"synthetic_count":0,"user_real_pct":0.0,"external_real_pct":100.0,"synthetic_pct":0.0,"skipped_keenable":false,"policy_note":"Strict real-data hierarchy applied: 0 user seed, 8 Keenable real web, 30 Hugging Face real rows, 0 last-resort synthetic."},"keenable_sources":[{"title":"Support & Triage Operations real world examples edge cases - reference guide #1","url":"https://example.org/support-triage-operations-real-world-examples-edge-cases/1","snippet":"Offline sample result 1 about Support & Triage Operations real world examples edge cases: teams routinely triage incoming requests by urgency, owner and category before responding to customers.","chars_fetched":1662,"provider":"keenable"},{"title":"Support & Triage Operations real world examples edge cases - reference guide #2","url":"https://example.org/support-triage-operations-real-world-examples-edge-cases/2","snippet":"Offline sample result 2 about Support & Triage Operations real world examples edge cases: teams routinely triage incoming requests by urgency, owner and category before responding to customers.","chars_fetched":1662,"provider":"keenable"},{"title":"Support & Triage Operations real world examples edge cases - reference guide #3","url":"https://example.org/support-triage-operations-real-world-examples-edge-cases/3","snippet":"Offline sample result 3 about Support & Triage Operations real world examples edge cases: teams routinely triage incoming requests by urgency, owner and category before responding to customers.","chars_fetched":1662,"provider":"keenable"}],"hf_datasets":[{"dataset_id":"offline-org/support-triage-operations","downloads":12345,"likes":42,"tags":["offline","fake"],"url":"https://huggingface.co/datasets/offline-org/support-triage-operations"},{"dataset_id":"offline-org/classification","downloads":12345,"likes":42,"tags":["offline","fake"],"url":"https://huggingface.co/datasets/offline-org/classification"}],"preview_samples":[{"id":"kn_001","system":"You are a fine-tuned Small Language Model specialized in Support & Triage Operations. Respond ONLY with a compact valid JSON object matching the confirmed schema.","user":"Customer report 1 via support-triage-operations-real-world-examples-edge-cases: the account owner says the invoice total does not match the quote and asks for a corrected statement within two business days.","assistant":"{\"category\": \"technical_bug\", \"domain\": \"Support & Triage Operations\", \"summary\": \"Customer report 1 via support-triage-operations-real-world-examples-edge-cases: the account owner says the invoice total\"}","source":"keenable_real","source_url":"https://example.org/support-triage-operations-real-world-examples-edge-cases/1","split":"train"},{"id":"kn_002","system":"You are a fine-tuned Small Language Model specialized in Support & Triage Operations. Respond ONLY with a compact valid JSON object matching the confirmed schema.","user":"Customer report 2 via support-triage-operations-real-world-examples-edge-cases: the account owner says the invoice total does not match the quote and asks for a corrected statement within two business days.","assistant":"{\"category\": \"security\", \"domain\": \"Support & Triage Operations\", \"summary\": \"Customer report 2 via support-triage-operations-real-world-examples-edge-cases: the account owner says the invoice total\"}","source":"keenable_real","source_url":"https://example.org/support-triage-operations-real-world-examples-edge-cases/1","split":"train"},{"id":"kn_003","system":"You are a fine-tuned Small Language Model specialized in Support & Triage Operations. Respond ONLY with a compact valid JSON object matching the confirmed schema.","user":"Customer report 3 via support-triage-operations-real-world-examples-edge-cases: the account owner says the invoice total does not match the quote and asks for a corrected statement within two business days.","assistant":"{\"category\": \"feature_request\", \"domain\": \"Support & Triage Operations\", \"summary\": \"Customer report 3 via support-triage-operations-real-world-examples-edge-cases: the account owner says the invoice total\"}","source":"keenable_real","source_url":"https://example.org/support-triage-operations-real-world-examples-edge-cases/1","split":"train"}]};
const ATTEMPT_FIXTURE = {"attempt_number":1,"phase":"final","model_id":"Qwen/Qwen2.5-3B-Instruct","gpu_code":"A100_40GB","instance_type":"1A100.40S.22V","is_spot":true,"verda_instance_id":"d2fd3f59-213d-43c9-b07a-b8fed74c9af4","verda_script_id":"f3ca6b7a-6e45-432c-956a-03e982f80852","hyperparams":{"lora_r":32,"lora_alpha":64,"lora_dropout":0.05,"learning_rate":0.00015,"epochs":3,"batch_size":4,"grad_accum_steps":4,"max_seq_len":2048,"warmup_ratio":0.06,"weight_decay":0.01,"quantization":"4bit-nf4","lr_scheduler":"cosine","eval_steps":10},"status":"provisioning","stop_reason":null,"duration_sec":0.0,"accrued_verda_usd":0.0,"final_train_loss":null,"final_eval_loss":null,"final_eval_accuracy":null,"loss_curve":[]};
const ARTIFACTS_FIXTURE = {"run_id":"run_1d874de305","files":["adapter/adapter_config.json","adapter/adapter_model.safetensors","adapter/tokenizer_config.json","train_slm.py","MODEL_CARD.md","dataset/train.jsonl","dataset/val.jsonl"],"size_bytes":187534,"download_url":"/api/v1/runs/run_1d874de305/download"};
const TELEMETRY_FIXTURE = [
{"telemetry":{"step":0,"total_steps":120,"epoch":0.0,"total_epochs":3.0,"train_loss":0.0,"eval_loss":null,"eval_accuracy":null,"format_compliance":null,"elapsed_gpu_seconds":0,"accrued_verda_usd":0.0,"eta_seconds":240,"gpu_utilization_pct":93.0,"phase":"final","status":"booting","message":"Loading base model weights (4-bit NF4)..."},"progress":{"stage":"training","status_text":"Loading base model weights (4-bit NF4)...","progress_pct":41.0,"eta_seconds":240,"elapsed_seconds":0},"directive":{"action":"continue","reasoning":"Training progressing within budget.","new_hyperparams":null},"total_accrued_verda_usd":0.0},
{"telemetry":{"step":4,"total_steps":120,"epoch":0.1,"total_epochs":3.0,"train_loss":1.5437,"eval_loss":1.5955,"eval_accuracy":0.4684,"format_compliance":0.7874,"elapsed_gpu_seconds":20,"accrued_verda_usd":0.0049,"eta_seconds":406,"gpu_utilization_pct":93.0,"phase":"final","status":"training","message":""},"progress":{"stage":"training","status_text":"Step 4/120 · loss 1.544","progress_pct":43.9,"eta_seconds":406,"elapsed_seconds":20},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.0049},
{"telemetry":{"step":8,"total_steps":120,"epoch":0.2,"total_epochs":3.0,"train_loss":1.3249,"eval_loss":1.3726,"eval_accuracy":0.5137,"format_compliance":0.8055,"elapsed_gpu_seconds":34,"accrued_verda_usd":0.0083,"eta_seconds":392,"gpu_utilization_pct":93.0,"phase":"final","status":"training","message":""},"progress":{"stage":"training","status_text":"Step 8/120 · loss 1.325","progress_pct":45.7,"eta_seconds":392,"elapsed_seconds":34},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.0083},
{"telemetry":{"step":12,"total_steps":120,"epoch":0.3,"total_epochs":3.0,"train_loss":1.1521,"eval_loss":1.1981,"eval_accuracy":0.5555,"format_compliance":0.8222,"elapsed_gpu_seconds":48,"accrued_verda_usd":0.0118,"eta_seconds":378,"gpu_utilization_pct":93.0,"phase":"final","status":"training","message":""},"progress":{"stage":"training","status_text":"Step 12/120 · loss 1.152","progress_pct":47.6,"eta_seconds":378,"elapsed_seconds":48},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.0118},
{"telemetry":{"step":16,"total_steps":120,"epoch":0.4,"total_epochs":3.0,"train_loss":0.9943,"eval_loss":1.0428,"eval_accuracy":0.5941,"format_compliance":0.8376,"elapsed_gpu_seconds":62,"accrued_verda_usd":0.0152,"eta_seconds":364,"gpu_utilization_pct":93.0,"phase":"final","status":"evaluating","message":""},"progress":{"stage":"evaluating","status_text":"Step 16/120 · loss 0.994","progress_pct":49.5,"eta_seconds":364,"elapsed_seconds":62},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.0152},
{"telemetry":{"step":20,"total_steps":120,"epoch":0.5,"total_epochs":3.0,"train_loss":0.8799,"eval_loss":0.9325,"eval_accuracy":0.6296,"format_compliance":0.8519,"elapsed_gpu_seconds":76,"accrued_verda_usd":0.0187,"eta_seconds":350,"gpu_utilization_pct":93.0,"phase":"final","status":"training","message":""},"progress":{"stage":"training","status_text":"Step 20/120 · loss 0.880","progress_pct":51.3,"eta_seconds":350,"elapsed_seconds":76},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.0187},
{"telemetry":{"step":24,"total_steps":120,"epoch":0.6,"total_epochs":3.0,"train_loss":0.7648,"eval_loss":0.8187,"eval_accuracy":0.6625,"format_compliance":0.865,"elapsed_gpu_seconds":90,"accrued_verda_usd":0.0221,"eta_seconds":336,"gpu_utilization_pct":93.0,"phase":"final","status":"training","message":""},"progress":{"stage":"training","status_text":"Step 24/120 · loss 0.765","progress_pct":53.2,"eta_seconds":336,"elapsed_seconds":90},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.0221},
{"telemetry":{"step":28,"total_steps":120,"epoch":0.7,"total_epochs":3.0,"train_loss":0.6901,"eval_loss":0.7412,"eval_accuracy":0.6933,"format_compliance":0.8773,"elapsed_gpu_seconds":104,"accrued_verda_usd":0.0255,"eta_seconds":322,"gpu_utilization_pct":93.0,"phase":"final","status":"training","message":""},"progress":{"stage":"training","status_text":"Step 28/120 · loss 0.690","progress_pct":55.1,"eta_seconds":322,"elapsed_seconds":104},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.0255},
{"telemetry":{"step":32,"total_steps":120,"epoch":0.8,"total_epochs":3.0,"train_loss":0.6061,"eval_loss":0.6532,"eval_accuracy":0.7225,"format_compliance":0.889,"elapsed_gpu_seconds":118,"accrued_verda_usd":0.029,"eta_seconds":308,"gpu_utilization_pct":93.0,"phase":"final","status":"evaluating","message":""},"progress":{"stage":"evaluating","status_text":"Step 32/120 · loss 0.606","progress_pct":56.9,"eta_seconds":308,"elapsed_seconds":118},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.029},
{"telemetry":{"step":36,"total_steps":120,"epoch":0.9,"total_epochs":3.0,"train_loss":0.5572,"eval_loss":0.6034,"eval_accuracy":0.7505,"format_compliance":0.9002,"elapsed_gpu_seconds":132,"accrued_verda_usd":0.0324,"eta_seconds":294,"gpu_utilization_pct":93.0,"phase":"final","status":"training","message":""},"progress":{"stage":"training","status_text":"Step 36/120 · loss 0.557","progress_pct":58.8,"eta_seconds":294,"elapsed_seconds":132},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.0324},
{"telemetry":{"step":40,"total_steps":120,"epoch":1.0,"total_epochs":3.0,"train_loss":0.4969,"eval_loss":0.5463,"eval_accuracy":0.7776,"format_compliance":0.911,"elapsed_gpu_seconds":146,"accrued_verda_usd":0.0359,"eta_seconds":280,"gpu_utilization_pct":93.0,"phase":"final","status":"training","message":""},"progress":{"stage":"training","status_text":"Step 40/120 · loss 0.497","progress_pct":60.7,"eta_seconds":280,"elapsed_seconds":146},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.0359},
{"telemetry":{"step":44,"total_steps":120,"epoch":1.1,"total_epochs":3.0,"train_loss":0.4635,"eval_loss":0.5167,"eval_accuracy":0.8037,"format_compliance":0.9215,"elapsed_gpu_seconds":160,"accrued_verda_usd":0.0393,"eta_seconds":266,"gpu_utilization_pct":93.0,"phase":"final","status":"training","message":""},"progress":{"stage":"training","status_text":"Step 44/120 · loss 0.464","progress_pct":62.5,"eta_seconds":266,"elapsed_seconds":160},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.0393},
{"telemetry":{"step":48,"total_steps":120,"epoch":1.2,"total_epochs":3.0,"train_loss":0.4223,"eval_loss":0.476,"eval_accuracy":0.8288,"format_compliance":0.9315,"elapsed_gpu_seconds":174,"accrued_verda_usd":0.0427,"eta_seconds":252,"gpu_utilization_pct":93.0,"phase":"final","status":"evaluating","message":""},"progress":{"stage":"evaluating","status_text":"Step 48/120 · loss 0.422","progress_pct":64.4,"eta_seconds":252,"elapsed_seconds":174},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.0427},
{"telemetry":{"step":52,"total_steps":120,"epoch":1.3,"total_epochs":3.0,"train_loss":0.3971,"eval_loss":0.4473,"eval_accuracy":0.8525,"format_compliance":0.941,"elapsed_gpu_seconds":188,"accrued_verda_usd":0.0462,"eta_seconds":238,"gpu_utilization_pct":93.0,"phase":"final","status":"training","message":""},"progress":{"stage":"training","status_text":"Step 52/120 · loss 0.397","progress_pct":66.3,"eta_seconds":238,"elapsed_seconds":188},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.0462},
{"telemetry":{"step":56,"total_steps":120,"epoch":1.4,"total_epochs":3.0,"train_loss":0.3716,"eval_loss":0.4182,"eval_accuracy":0.8745,"format_compliance":0.9498,"elapsed_gpu_seconds":202,"accrued_verda_usd":0.0496,"eta_seconds":224,"gpu_utilization_pct":93.0,"phase":"final","status":"training","message":""},"progress":{"stage":"training","status_text":"Step 56/120 · loss 0.372","progress_pct":68.1,"eta_seconds":224,"elapsed_seconds":202},"directive":{"action":"continue","reasoning":"Loss & accuracy improving cleanly.","new_hyperparams":null},"total_accrued_verda_usd":0.0496},
{"telemetry":{"step":60,"total_steps":120,"epoch":1.5,"total_epochs":3.0,"train_loss":0.35,"eval_loss":0.3966,"eval_accuracy":0.8946,"format_compliance":0.9578,"elapsed_gpu_seconds":216,"accrued_verda_usd":0.053,"eta_seconds":210,"gpu_utilization_pct":93.0,"phase":"final","status":"training","message":""},"progress":{"stage":"training","status_text":"Step 60/120 · loss 0.350","progress_pct":70.0,"eta_seconds":210,"elapsed_seconds":216},"directive":{"action":"stop_early_success","reasoning":"Validation accuracy (89.5%) reached target (88%). Stopping early to preserve best weights and Verda GPU margin.","new_hyperparams":null},"total_accrued_verda_usd":0.053}
];
const DEPLOYMENT_FIXTURE = {"deployment_id":"dep_0433a06441","run_id":"run_1d874de305","deployment_name":"vf-sort-our-support-t-06441","model_name":"sort-our-support-tickets","base_model_id":"Qwen/Qwen2.5-3B-Instruct","sfs_weights_path":"/mnt/one/verdaforge/run_1d874de305/lora_adapter","status":"healthy","gpu_type":"L40S","gpu_hourly_usd":1.14,"min_replicas":0,"max_replicas":2,"is_spot":true,"verda_container_url":"https://containers.offline.invalid/vf-sort-our-support-t-06441","customer_endpoint_url":"http://localhost:8010/api/v1/deployments/dep_0433a06441","chat_completions_url":"http://localhost:8010/api/v1/deployments/dep_0433a06441/v1/chat/completions","api_key":"test-mode-key","verda_console_url":"https://console.verda.com/containers","verda_container_payload":{"name":"vf-sort-our-support-t-06441","is_spot":true,"compute":{"name":"L40S","size":1},"scaling":{"min_replica_count":0,"max_replica_count":2,"queue_message_ttl_seconds":300,"concurrent_requests_per_replica":10,"scale_down_policy":{"delay_seconds":300},"scale_up_policy":{"delay_seconds":10},"scaling_triggers":{"queue_load":{"threshold":1}}}},"created_at":"2026-12-04T10:07:10Z"};
const STATUS_FIXTURE = {"app_name":"VerdaForge","branch":"main","keenable_mode":"keyless","active_llm_provider":"heuristic","active_llm_models":{"fast":"heuristic-v1","strong":"heuristic-v1"},"verda_cloud_configured":true,"verda_balance_usd":0,"verda_location_code":"FIN-01","verda_cuda_image":"24.04.cuda12.9.docker","verda_sfs_volume_id":"2dfd05ec-7976-4404-b579-12d96fcedd0c","verda_sfs_mount_path":"/mnt/one","verda_console_url":"https://console.verda.com","warm_gpu_worker":{"worker_id":"wrk_37ad559929","instance_id":"d2fd3f59-213d-43c9-b07a-b8fed74c9af4","gpu_code":"A100_40GB","instance_type":"1A100.40S.22V","vram_gb":40,"is_spot":true,"status":"cold","env_ready":false,"sfs_mounted":true,"active_run_id":null,"queued_jobs":0,"idle_seconds":0,"keep_warm_ttl_seconds":1800},"creem_configured":false,"creem_mode":"test","creem_split_accounts":{"verda":"settlements@verda.com","boat":"settlements@boat.dev","us":"VerdaForge (Merchant)"},"platform_margin_pct":35.0,"gpu_catalog":[{"code":"V100","display_name":"1x NVIDIA Tesla V100 (16GB)","container_compute_name":"L40S","vram_gb":16,"hourly_usd":0.271,"spot_hourly_usd":0.136,"serverless_hourly_usd":2.29,"serverless_spot_usd":1.14,"tflops_bf16":125.0,"instance_type":"1V100.4V"},{"code":"A100_40GB","display_name":"1x NVIDIA A100 SXM (40GB)","container_compute_name":"L40S","vram_gb":40,"hourly_usd":1.768,"spot_hourly_usd":0.884,"serverless_hourly_usd":2.29,"serverless_spot_usd":1.14,"tflops_bf16":312.0,"instance_type":"1A100.40S.22V"}],"slm_catalog":[{"model_id":"Qwen/Qwen2.5-0.5B-Instruct","short_name":"Qwen2.5-0.5B","params_b":0.5,"vram_qlora_gb":8,"vram_serve_gb":6,"base_tokens_per_sec":220.0,"strengths":"Ultra-low latency routing, classification, and high-volume JSON tagging","gated":false,"lora_target_modules":["q_proj","k_proj","v_proj","o_proj","gate_proj","up_proj","down_proj"]},{"model_id":"Qwen/Qwen2.5-1.5B-Instruct","short_name":"Qwen2.5-1.5B","params_b":1.5,"vram_qlora_gb":12,"vram_serve_gb":10,"base_tokens_per_sec":150.0,"strengths":"Best accuracy-per-dollar for structured JSON, classification, and extraction","gated":false,"lora_target_modules":["q_proj","k_proj","v_proj","o_proj","gate_proj","up_proj","down_proj"]}]};
const CURATION_LINES = ["Fetching 5 Keenable web pages and real HF dataset rows...","Kimi K3.1 Pro extracting real domain training pairs from Keenable pages...","Dataset ready: 38 examples (100% real data).","Dataset ready (38 rows). Provisioning live Verda 1x NVIDIA A100 SXM (40GB) in FIN-01...","Verda GPU 1A100.40S.22V (d2fd3f59-213d-43c9-b07a-b8fed74c9af4) booting...","Verda GPU 1A100.40S.22V online — preparing CUDA & PyTorch environment...","Verda GPU VM online - mounting storage & checking persistent PyTorch environment...","Installing CUDA toolkit, PyTorch, transformers, peft, bitsandbytes (one-time)...","Warming up CUDA kernels..."];

// ---------------------------------------------------------------------------------------------
// Test mode: an in-memory fake backend with the same routes and response shapes as /api/v1.
// Loaded by app.js with a dynamic import() only when test mode is on. Never touches the network,
// localStorage or the URL.
// ---------------------------------------------------------------------------------------------
export const SAMPLE_PROMPT = "Sort our support tickets by urgency and route them to the right team.";

const TRAIN_MS = { first: 2500, step: 620 }; // curation + provisioning, then one telemetry point every 620 ms (~12 s in total)
const clone = (value) => structuredClone(value);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const stamp = () => new Date().toISOString().replace(/\.\d+Z$/, "Z");
const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

function httpError(status, detail) {
  const error = new Error(detail);
  error.status = status;
  return error;
}

export function create() {
  let session = null;
  let run = null;
  let turbo = false; // fast-forwarding: almost no fake latency
  let seq = 0;
  const STAGES = ["data_curation", "gpu_provisioning", "training", "evaluating", "packaging", "completed"];
  const stageNumber = (stage) => Math.max(1, STAGES.indexOf(stage) + 1);
  const nextId = (prefix) => `${prefix}_test${String(++seq).padStart(4, "0")}`;

  const optionOf = (s, id) => s.options.find((o) => o.option_id === id) || s.options.find((o) => o.recommended) || s.options[0];
  const ownSession = (parts) => {
    if (!session || parts[1] !== session.session_id) throw httpError(404, "Session not found");
    return session;
  };
  const touch = (s) => {
    s.updated_at = stamp();
    return s;
  };

  // ------------------------------------------------------------------ sessions
  function createSession(payload) {
    const s = clone(SESSION_FIXTURE);
    const prompt = String(payload.prompt || "").trim() || SAMPLE_PROMPT;
    const budget = Number(payload.budget_usd) || 100;
    s.session_id = nextId("sess");
    s.created_at = s.updated_at = stamp();
    s.request = {
      ...s.request,
      prompt,
      budget_usd: budget,
      usage: { ...s.request.usage, ...(payload.usage || {}) },
      seed_data: payload.seed_data ?? null,
      seed_data_format: payload.seed_data_format || "auto",
    };
    s.messages[0].content = prompt;
    s.messages[1].content = s.messages[1].content.replace("$149.00", money.format(budget));
    if (s.request.seed_data) {
      const rows = s.request.seed_data.split(/\r?\n/).filter((line) => line.trim()).length;
      s.seed_audit = {
        ...s.seed_audit,
        total_rows: rows,
        clean_rows: rows,
        detected_format: "auto",
        is_sufficient: rows >= s.seed_audit.sufficient_threshold,
        quality_summary: `Test mode: your file is not parsed. ${rows} lines counted.`,
      };
    }
    session = s;
    run = stopRun(run);
    return s;
  }

  function sessionRoute(method, parts, query, body) {
    if (method === "POST" && parts.length === 1) return createSession(body);
    const s = ownSession(parts);
    const tail = parts.slice(2).join("/");
    if (method === "GET" && tail === "") return s;
    if (method === "GET" && tail === "checkout/status") return s;
    if (method === "GET" && tail === "subscribe/status") return s;
    if (method !== "POST") throw httpError(404, "Not found");
    if (tail === "chat") {
      const message = String(body.message || "").trim();
      if (!message) throw httpError(422, "message is required");
      s.messages.push(
        { role: "user", content: message, timestamp: stamp() },
        { role: "assistant", content: `Noted: "${message}". Test mode keeps the same three sample pairs, so nothing changed above.`, timestamp: stamp() },
      );
      return touch(s);
    }
    if (tail === "sample-io") {
      if (s.run_id) throw httpError(409, "Training has already started; the examples can no longer be changed.");
      const pairs = Array.isArray(body.pairs) ? body.pairs : [];
      if (!pairs.length || pairs.some((p) => !String(p.input_text || "").trim() || !String(p.output_text || "").trim()))
        throw httpError(422, "Every example needs an input and an output.");
      s.sample_io_pairs = pairs.map((p, i) => ({
        id: s.sample_io_pairs[i]?.id || `io_${i + 1}`,
        input_text: String(p.input_text).trim(),
        output_text: String(p.output_text).trim(),
        rationale: "Edited by the customer.",
      }));
      return touch(s);
    }
    if (tail === "confirm-io") {
      if (!s.options.length) s.options = clone(OPTIONS_FIXTURE);
      s.io_confirmed = true;
      s.status = "options_ready";
      if (!s.messages.some((m) => m.content === CONFIRM_MESSAGES[0].content)) s.messages.push(...clone(CONFIRM_MESSAGES));
      return touch(s);
    }
    if (tail === "checkout") {
      if (!s.options.length) throw httpError(409, "Confirm the sample examples first.");
      const option = optionOf(s, body.option_id);
      s.selected_option_id = option.option_id;
      s.delivery_mode = body.delivery_mode === "hosted" ? "hosted" : "download";
      s.checkout_id = nextId("chk");
      s.checkout_url = "https://YOUR-CHECKOUT/test-checkout";
      s.checkout_product_id = nextId("prod");
      s.checkout_status = "pending";
      s.creem_mode = "test_sandbox"; // nothing is ever charged, whatever the toggle says
      s.status = "checkout_pending";
      return touch(s);
    }
    if (tail === "sandbox-confirm") {
      if (!s.checkout_id) throw httpError(409, "No checkout");
      if (query.get("kind") === "subscription") {
        s.subscription_status = "active";
        return touch(s);
      }
      s.checkout_status = "completed";
      s.status = "paid";
      if (s.delivery_mode === "hosted") s.subscription_status = "active"; // the hosted plan's training invoice also opens the subscription
      return touch(s);
    }
    if (tail === "subscribe") {
      if (!s.options.length) throw httpError(409, "Confirm the sample examples first.");
      if (body.option_id) s.selected_option_id = optionOf(s, body.option_id).option_id;
      s.subscription_status = "pending";
      s.subscription_checkout_url = "#";
      s.subscription_creem_mode = "test_sandbox";
      return touch(s);
    }
    if (tail === "start") {
      if (s.checkout_status !== "completed") throw httpError(402, "Payment is required before training can start.");
      const retry = query.get("retry_failed_run");
      if (run && s.run_id && s.run_id !== retry) return snapshot(run); // one run per session
      stopRun(run);
      run = beginRun(s);
      s.run_id = run.snap.run_id;
      s.status = "training";
      touch(s);
      return snapshot(run);
    }
    throw httpError(404, "Not found");
  }

  // ------------------------------------------------------------------ runs (12 s simulated training)
  function stopRun(r) {
    if (r) for (const t of r.timers) clearTimeout(t);
    return null;
  }

  function snapshot(r) {
    return clone(r.snap);
  }

  function beginRun(s) {
    const snap = clone(RUN_FIXTURE);
    Object.assign(snap, {
      run_id: nextId("run"),
      session_id: s.session_id,
      status: "curating",
      created_at: stamp(),
      completed_at: null,
      task_spec: clone(s.task_spec),
      selected_option: clone(optionOf(s, s.selected_option_id)),
      progress: { run_id: "", revision: 0, state: "curating", stage_number: 1, stage_count: 6, heartbeat: stamp(), error: null, stage: "data_curation", status_text: "Starting strict real-data curation...", progress_pct: 5, eta_seconds: 12, elapsed_seconds: 0 },
      dataset: null,
      attempts: [],
      kimi_decisions: [],
      total_accrued_verda_usd: 0,
      early_stop_savings_usd: 0,
      final_accuracy: null,
      artifact_ready: false,
      sfs_synced: false,
      deployment: null,
    });
    let revision = 0;
    const withRev = (p, state) => ({
      ...p,
      run_id: snap.run_id,
      revision: ++revision,
      state,
      stage_number: stageNumber(p.stage),
      stage_count: 6,
      heartbeat: stamp(),
      error: null,
    });
    const r = { snap, sources: new Set(), timers: [], events: [], next: 0, done: false };
    const finalProgress = clone(RUN_FIXTURE.progress);
    const at = (ms, name, apply) => r.events.push({ ms, name, apply });
    const setProgress = (stage, text, pct, eta, status) => {
      if (status) snap.status = status;
      snap.progress = withRev(
        { stage, status_text: text, progress_pct: Math.max(pct, snap.progress.progress_pct || 0, 0), eta_seconds: eta, elapsed_seconds: Math.round(snap.progress.elapsed_seconds) },
        snap.status,
      );
      return clone(snap.progress);
    };
    const lines = CURATION_LINES;
    at(500, "progress", () => setProgress("data_curation", lines[0], 12, 11));
    at(1000, "progress", () => setProgress("data_curation", lines[1], 20, 10));
    at(1500, "dataset_ready", () => {
      snap.dataset = clone(DATASET_FIXTURE);
      return clone(DATASET_FIXTURE);
    });
    at(1600, "progress", () => setProgress("data_curation", lines[2], 28, 9));
    at(1900, "progress", () => setProgress("gpu_provisioning", lines[3], 33, 8, "provisioning"));
    at(2200, "attempt_started", () => {
      const attempt = { ...clone(ATTEMPT_FIXTURE), loss_curve: [] };
      snap.attempts = [attempt];
      return clone(attempt);
    });
    at(2300, "progress", () => setProgress("gpu_provisioning", lines[5], 38, 8));

    const last = TELEMETRY_FIXTURE.length - 1;
    TELEMETRY_FIXTURE.forEach((fixture, i) => {
      at(TRAIN_MS.first + i * TRAIN_MS.step, "telemetry", () => {
        const data = clone(fixture);
        const remaining = Math.round((last - i) * (TRAIN_MS.step / 1000));
        const pct = i === 0 ? 41 : Math.round((41 + (i / last) * 55) * 10) / 10;
        data.telemetry.eta_seconds = remaining;
        data.progress = withRev(
          { ...data.progress, progress_pct: Math.max(pct, snap.progress.progress_pct || 0), eta_seconds: remaining, elapsed_seconds: Math.round((TRAIN_MS.first + i * TRAIN_MS.step) / 1000) },
          "training",
        );
        const t = data.telemetry;
        const attempt = snap.attempts[0];
        snap.progress = clone(data.progress);
        snap.status = "training";
        snap.total_accrued_verda_usd = data.total_accrued_verda_usd;
        attempt.status = "running";
        attempt.accrued_verda_usd = data.total_accrued_verda_usd;
        if (t.step > 0)
          attempt.loss_curve.push({ step: t.step, epoch: t.epoch, train_loss: t.train_loss, eval_loss: t.eval_loss, eval_accuracy: t.eval_accuracy, timestamp: stamp() });
        if (data.directive.action !== "continue")
          snap.kimi_decisions.push({ timestamp: stamp(), stage: `step_${t.step}`, action: data.directive.action, reasoning: data.directive.reasoning });
        return data;
      });
    });
    const endAt = TRAIN_MS.first + last * TRAIN_MS.step;
    at(endAt + 150, "artifacts_ready", () => {
      snap.artifact_ready = true;
      snap.artifact_files = clone(ARTIFACTS_FIXTURE.files);
      snap.artifact_size_bytes = ARTIFACTS_FIXTURE.size_bytes;
      return { ...clone(ARTIFACTS_FIXTURE), run_id: snap.run_id, download_url: `/api/v1/runs/${snap.run_id}/download` };
    });
    at(endAt + 250, "progress", () => setProgress("training", "Adapter saved & synced to Shared NVMe volume.", 99, 0));
    at(endAt + 450, "run_complete", () => {
      const attempt = snap.attempts[0];
      Object.assign(attempt, {
        status: "completed",
        stop_reason: "stop_early_success",
        duration_sec: Math.round(endAt / 1000),
        final_train_loss: RUN_FIXTURE.attempts[0].final_train_loss,
        final_eval_loss: RUN_FIXTURE.attempts[0].final_eval_loss,
        final_eval_accuracy: RUN_FIXTURE.attempts[0].final_eval_accuracy,
      });
      Object.assign(snap, {
        status: "completed",
        completed_at: stamp(),
        progress: withRev({ ...finalProgress, progress_pct: 100, eta_seconds: 0, elapsed_seconds: Math.round(endAt / 1000) }, "completed"),
        final_accuracy: RUN_FIXTURE.final_accuracy,
        total_accrued_verda_usd: RUN_FIXTURE.total_accrued_verda_usd,
        early_stop_savings_usd: RUN_FIXTURE.early_stop_savings_usd,
        sfs_synced: true,
      });
      r.done = true;
      return clone(snap);
    });
    r.events.forEach((event, index) => r.timers.push(setTimeout(() => fire(r, index), event.ms)));
    return r;
  }

  function fire(r, index) {
    if (index < r.next) return;
    while (r.next <= index) {
      const event = r.events[r.next++];
      const data = event.apply();
      for (const source of [...r.sources]) source.emit(event.name, data);
    }
  }

  // Jumps to the end of the simulated run (used when a later step is opened directly).
  function finishRun() {
    if (!run) return;
    for (const t of run.timers) clearTimeout(t);
    fire(run, run.events.length - 1);
  }

  function openStream(runId) {
    const listeners = new Map();
    const source = {
      readyState: 0,
      url: `test-mode:runs/${runId}/stream`,
      addEventListener(name, fn) {
        if (!listeners.has(name)) listeners.set(name, new Set());
        listeners.get(name).add(fn);
      },
      removeEventListener(name, fn) {
        listeners.get(name)?.delete(fn);
      },
      close() {
        source.readyState = 2;
        run?.sources.delete(source);
      },
      emit(name, data) {
        if (source.readyState === 2) return;
        const event = { type: name, data: JSON.stringify(data ?? {}), target: source };
        for (const fn of [...(listeners.get(name) || [])]) fn(event);
      },
    };
    const r = run && run.snap.run_id === runId ? run : null;
    if (r && !r.done) r.sources.add(source); // events fired right away (fast-forward) still reach this stream
    setTimeout(() => {
      if (source.readyState === 2 || !r) return;
      source.readyState = 1;
      source.emit("open", {});
      source.emit(r.done ? "run_complete" : "run_snapshot", snapshot(r));
    }, 0);
    return source;
  }

  function runRoute(method, parts, body) {
    if (!run || parts[1] !== run.snap.run_id) throw httpError(404, "Run not found");
    if (method === "GET" && parts.length === 2) return snapshot(run);
    if (method === "POST" && parts[2] === "deploy") {
      if (run.snap.status !== "completed") throw httpError(409, "The run has not completed yet.");
      if (run.deployment) return clone(run.deployment); // idempotent: one deployment per run
      const dep = clone(DEPLOYMENT_FIXTURE);
      Object.assign(dep, {
        deployment_id: nextId("dep"),
        run_id: run.snap.run_id,
        model_name: run.snap.task_spec?.slug || dep.model_name,
        status: "deploying",
        error: null,
        min_replicas: body.min_replicas ?? dep.min_replicas,
        max_replicas: body.max_replicas ?? dep.max_replicas,
        is_spot: body.is_spot ?? dep.is_spot,
        verda_container_url: "https://YOUR-ENDPOINT/container",
        customer_endpoint_url: "https://YOUR-ENDPOINT",
        chat_completions_url: "https://YOUR-ENDPOINT/v1/chat/completions",
        api_key: "test-mode-key",
        verda_console_url: "https://YOUR-ENDPOINT/console",
        created_at: stamp(),
      });
      run.deployment = dep;
      run.snap.deployment = dep;
      run.polls = 0;
      run.deployedAt = Date.now();
      return clone(dep);
    }
    throw httpError(404, "Not found");
  }

  function deploymentRoute(method, parts) {
    const dep = run?.deployment;
    if (!dep || parts[1] !== dep.deployment_id) throw httpError(404, "Deployment not found");
    if (method !== "GET" || parts.length !== 2) throw httpError(404, "Not found");
    run.polls += 1;
    if (dep.status === "deploying" && (run.polls >= 2 || Date.now() - run.deployedAt >= 1500)) dep.status = "healthy";
    run.snap.deployment = dep;
    return dep;
  }

  // ------------------------------------------------------------------ the request() seam
  async function request(path, body) {
    const [pathname, search = ""] = String(path).split("?");
    const parts = pathname.split("/").map(decodeURIComponent);
    const method = body === undefined ? "GET" : "POST";
    const quick = parts[0] === "status" || ((parts[0] === "runs" || parts[0] === "deployments") && method === "GET");
    await sleep(turbo || quick ? 40 : 400 + Math.random() * 300);
    let result;
    if (parts[0] === "status") result = STATUS_FIXTURE;
    else if (parts[0] === "sessions") result = sessionRoute(method, parts, new URLSearchParams(search), body || {});
    else if (parts[0] === "runs") result = runRoute(method, parts, body || {});
    else if (parts[0] === "deployments") result = deploymentRoute(method, parts);
    else throw httpError(404, "Not found");
    return clone(result);
  }

  return {
    request,
    openStream,
    finishRun,
    // runs `work` with almost no fake latency (silent fast-forward to a later step)
    async turbo(work) {
      turbo = true;
      try {
        return await work();
      } finally {
        turbo = false;
      }
    },
  };
}

// The strip under the step bar: always visible while test mode is on.
export function mountStrip(flow, { canExit }) {
  const top = flow.querySelector(".flow__top");
  const strip = document.createElement("div");
  strip.className = "flow__demo";
  strip.id = "demo-strip";
  strip.setAttribute("role", "status");
  const text = document.createElement("span");
  text.className = "flow__demo-text";
  text.textContent = "Test mode · sample data · nothing is charged or trained";
  strip.append(text);
  if (canExit) {
    const exit = document.createElement("button");
    exit.type = "button";
    exit.id = "demo-exit";
    exit.className = "flow__demo-exit";
    exit.textContent = "Exit test mode";
    exit.addEventListener("click", () => {
      const url = new URL(location.href);
      url.searchParams.delete("demo");
      url.hash = "";
      history.replaceState(null, "", url.pathname + url.search);
      location.reload();
    });
    strip.append(exit);
  }
  top.after(strip);
  return strip;
}
