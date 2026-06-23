/** MathWeaver 共享:i18n + 设置弹窗 + 账号角色标签(library / lessons 页使用) */
(function () {
  'use strict';
  const PAGE = location.pathname.startsWith('/lessons') ? 'lessons'
    : location.pathname.startsWith('/library') ? 'library' : 'other';

  const COMMON = {
    zh: {
      ui_confirm: '请确认', ui_alert: '提示', ui_ok: '确定', ui_cancel: '取消', ui_got_it: '知道了',
      set_title: '设置', set_lang: '界面语言 / Language', set_account: '账号', set_settings: '设置',
      set_hint_user: 'LLM / 中转站等敏感配置已统一由管理员在后台管理。未配置时应用运行于 demo 模式。',
      btn_cancel: '取消', btn_save: '保存', btn_logout: '退出登录',
      t_theme: '切换主题', t_logout: '退出登录', t_dlgclose: '关闭',
      role_student: '学生', role_teacher: '教师', role_admin: '管理员',
      saved: '已保存', created: '已创建', deleted: '已删除', updated: '已更新',
      uploading: '上传中…', loading: '加载中…', page_word: '第', page_abbr: 'P',
    },
    en: {
      ui_confirm: 'Please confirm', ui_alert: 'Notice', ui_ok: 'OK', ui_cancel: 'Cancel', ui_got_it: 'Got it',
      set_title: 'Settings', set_lang: 'Interface language / 界面语言', set_account: 'Account', set_settings: 'Settings',
      set_hint_user: 'LLM / relay settings are managed by the admin in the backend. Runs in demo mode when unconfigured.',
      btn_cancel: 'Cancel', btn_save: 'Save', btn_logout: 'Log out',
      t_theme: 'Toggle theme', t_logout: 'Log out', t_dlgclose: 'Close',
      role_student: 'Student', role_teacher: 'Teacher', role_admin: 'Admin',
      saved: 'Saved', created: 'Created', deleted: 'Deleted', updated: 'Updated',
      uploading: 'Uploading…', loading: 'Loading…', page_word: 'Page', page_abbr: 'P',
    },
  };

  const LIBRARY = {
    zh: {
      doc_title: '教材题解库 · MathWeaver',
      brand_tag: '学科 · 教材 · 章节 · 练习题 · 题解<br>没有答案的题，一键问 AI',
      back_ai: '返回 MathWeaver AI 解题', go_lessons: '教案库 · 导入与在线阅读',
      subj_head: 'SUBJECTS · 学科', all_subjects: '全部学科',
      search_ph: '搜索教材名 / 作者 / ISBN…',
      sort_answers: '按答案数量', sort_exercises: '按题目数量', sort_recent: '按最近更新',
      lib_title: '教材题解库', all_books: '全部教材',
      new_tb: '新建教材', no_books: '没有找到匹配的教材。',
      no_books_edit: '点击「新建教材」开始建库。', no_books_search: '试试换个关键词，或清空 ISBN 中的横线再搜。',
      answers_n: '{n} 答案', exercises_n: '{n} 题', verified_n: '{n} 已验证', chapters_n: '{n} 章',
      book_nf: '教材不存在', ex_nf: '题目不存在',
      chapters_head: 'CHAPTERS · 章节目录', exercises_head: 'EXERCISES · 练习题',
      edit_tb: '编辑教材', add_ch: '添加章节', add_ex: '添加题目', del_tb: '删除教材',
      all_chapters: '全部', all_chapters_desc: '所有章节的题目',
      ex_count: '{n} 题', solved_count: '{n} 已解答',
      search_ex_ph: '章节内搜索题干 / 题号 / 标签…', page_ph: '页码', verified_only: '只看已验证',
      edit_ch_title: '编辑章节', add_ch_title: '添加章节',
      lesson_links: '关联教案', lesson_loading: '加载中…',
      no_lessons: '还没有教案关联本教材', no_lessons_ro: '暂无教案关联到本教材。',
      new_lesson: '新建关联教案', lessons_linked: '{n} 篇教案关联本教材',
      filter_draft: '草稿', filter_archived: '已下架', lp_companion: '《{title}》配套教案',
      lesson_created: '已创建关联教案，跳转到编辑器…',
      ai_graph: 'AI 证明图谱', solutions: '解答', lesson_refs: '被教案引用',
      lesson_refs_n: '{n} 篇教案使用了这道题',
      solutions_pub: '{n} 个已发布', solutions_pending: '{n} 个审核中',
      no_solutions: '暂无答案', no_solutions_edit: '点击上方「添加解答」录入权威题解，或',
      gen_graph_btn: 'AI 生成图谱与解答', regen_graph_btn: '重新生成',
      graph_has: '已生成 · 可重新生成', graph_none: '点击右下「生成图谱」，AI 自动构建分层证明并嵌入此处',
      ask_has: 'AI 已生成<b>分层证明图谱</b>与结构化解答。可在下方查看，或重新生成。',
      ask_visible: '对现有解法想要<b>结构化推理图</b>?交给 MathWeaver AI 生成可视化证明图谱与分层解答。',
      ask_none: '<b>这道题还没有答案。</b>一键交给 MathWeaver AI:在本页内联生成证明图谱与完整解答,并自动回填题库。',
      ai_workbench: '完整 AI 工作台', no_ex_match: '没有符合条件的题目。',
      edit_ex: '编辑题目', add_sol: '添加解答', del_ex: '删除题目',
      unverify: '取消验证', verify: '验证', publish: '发布', useful: '有用',
      anonymous: '匿名', solution_default: '解答', preview: '预览区…',
      status_verified: '已验证', status_published: '已发布', status_pending: '审核中', status_none: '暂无答案',
      kind_standard: '标准解', kind_teacher: '教师解', kind_user: '用户解', kind_ai: 'AI 解答', kind_default: '解答',
      pending_ai: ' · AI 生成待复核',
      del_tb_title: '删除教材', del_tb_msg: '删除教材《{title}》后，其全部章节、题目与解答都将被永久删除，且不可恢复。确定继续吗？',
      del_tb_btn: '删除教材', del_ex_msg: '删除这道题后，其所有解答将一并删除，且不可恢复。确定继续吗？',
      del_ex_title: '删除题目', del_ex_btn: '删除题目',
      del_ch_msg: '删除该章节后，章节内的题目与解答将一并删除，且不可恢复。确定继续吗？',
      del_ch_title: '删除章节', del_ch_btn: '删除章节',
      del_sol_msg: '确定删除该解答吗？此操作不可恢复。', del_sol_title: '删除解答', del_sol_btn: '删除',
      edit_tb_dlg: '编辑教材', new_tb_dlg: '新建教材',
      tb_dlg_sub: '填写教材基本信息。创建后进入教材页可继续添加章节与题目。',
      lbl_tb_title: '教材标题', lbl_subject: '学科', lbl_edition: '版本', lbl_authors: '作者',
      lbl_publisher: '出版社', lbl_isbn: 'ISBN', lbl_hue: '封面色相 0-360', lbl_intro: '简介',
      ph_tb_title: '如:数学分析(上册)', ph_edition: '如:第四版', uncategorized: '(未分类)',
      new_subject: '新建学科名称', create_tb: '创建教材', need_tb_title: '请填写教材标题',
      tb_saved: '教材已创建', edit_ch: '编辑章节', add_ch: '添加章节',
      lbl_ch_no: '章节号', lbl_ch_title: '标题', lbl_ch_start: '起始页', lbl_ch_end: '结束页',
      ph_ch_no: '如:第2章', ph_ch_title: '如:面积法与勾股定理',
      ch_deleted: '章节已删除', edit_ex_dlg: '编辑题目', add_ex_dlg: '添加题目',
      lbl_ex_no: '题号', lbl_ex_page: '页码', lbl_ex_chapter: '所属章节', lbl_ex_diff: '难度 1-5',
      lbl_ex_q: '题干 (支持 $LaTeX$、![图](url)、@[video](url))',
      lbl_ex_tags: '标签 (逗号分隔)', no_chapter: '(不分章)',
      ph_ex_no: '如:习题2.3 第1题', insert_media: '插入图片/视频', need_ex_q: '请填写题干',
      add_sol_dlg: '添加解答', lbl_sol_kind: '类型', lbl_sol_author: '作者署名',
      ph_sol_author: '如:教研组 / 李老师', lbl_sol_body: '解答内容 (Markdown · $LaTeX$ · 图片/视频)',
      ph_sol_body: '书写完整解题过程…', lbl_sol_preview: '实时预览',
      sol_verified_chk: '标记为「已验证」(直接对所有学生发布为权威解答)',
      pub_sol: '发布解答', need_sol_body: '请填写解答内容', sol_published: '解答已发布',
      graph_panel: 'AI 证明图谱', zoom_out: '缩小', zoom_in: '放大', zoom_fit: '适应窗口',
      graph_hint: '左键拖动平移 · 滚轮缩放 · 拖动节点可调整位置',
      graph_ok: '逻辑校验通过', graph_warn: '{n} 处待复核',
      graph_meta: '{nodes} 节点 · {edges} 边 · {layers} 个推理层',
      expand_workbench: '在 AI 工作台展开',
      ntype_goal: '目标', ntype_given: '已知', ntype_axiom: '公理', ntype_definition: '定义',
      ntype_hypothesis: '假设', ntype_lemma: '引理', ntype_theorem: '定理', ntype_step: '步骤',
      ntype_claim: '命题', ntype_conclusion: '结论', ntype_construction: '构造', ntype_case: '分类', ntype_result: '结论',
      solutions_count: '{n} 个解答', pending_count: '{n} 待审',
      edit_chapter: '编辑章节', score_title: '评分 {score}', diff_title: '难度 {d}/5',
    },
    en: {
      doc_title: 'Textbook Solutions · MathWeaver',
      brand_tag: 'Subject · Textbook · Chapter · Exercise · Solutions<br>No answer? Ask AI in one click.',
      back_ai: 'Back to MathWeaver AI', go_lessons: 'Lesson plans · Import & read online',
      subj_head: 'SUBJECTS', all_subjects: 'All subjects',
      search_ph: 'Search title / author / ISBN…',
      sort_answers: 'By answer count', sort_exercises: 'By exercise count', sort_recent: 'Recently updated',
      lib_title: 'Textbook library', all_books: 'All textbooks',
      new_tb: 'New textbook', no_books: 'No matching textbooks found.',
      no_books_edit: 'Click "New textbook" to start building the library.',
      no_books_search: 'Try another keyword, or remove hyphens from the ISBN.',
      answers_n: '{n} answers', exercises_n: '{n} exercises', verified_n: '{n} verified', chapters_n: '{n} ch.',
      book_nf: 'Textbook not found', ex_nf: 'Exercise not found',
      chapters_head: 'CHAPTERS', exercises_head: 'EXERCISES',
      edit_tb: 'Edit textbook', add_ch: 'Add chapter', add_ex: 'Add exercise', del_tb: 'Delete textbook',
      all_chapters: 'All', all_chapters_desc: 'Exercises from all chapters',
      ex_count: '{n} ex.', solved_count: '{n} solved',
      search_ex_ph: 'Search within chapter: stem / no. / tags…', page_ph: 'Page', verified_only: 'Verified only',
      edit_ch_title: 'Edit chapter', add_ch_title: 'Add chapter',
      lesson_links: 'Linked lesson plans', lesson_loading: 'Loading…',
      no_lessons: 'No lesson plans linked yet', no_lessons_ro: 'No lesson plans linked to this textbook.',
      new_lesson: 'New linked lesson', lessons_linked: '{n} lesson plan(s) linked',
      filter_draft: 'Draft', filter_archived: 'Archived', lp_companion: 'Lesson plan for "{title}"',
      lesson_created: 'Lesson plan created — opening editor…',
      ai_graph: 'AI proof graph', solutions: 'Solutions', lesson_refs: 'Referenced by lesson plans',
      lesson_refs_n: '{n} lesson plan(s) use this exercise',
      solutions_pub: '{n} published', solutions_pending: '{n} under review',
      no_solutions: 'No answers yet', no_solutions_edit: 'Click "Add solution" above, or ',
      gen_graph_btn: 'Generate graph & solution', regen_graph_btn: 'Regenerate',
      graph_has: 'Generated · can regenerate', graph_none: 'Click "Generate graph" — AI builds a layered proof graph here',
      ask_has: 'AI has generated a <b>layered proof graph</b> and structured solution. View below or regenerate.',
      ask_visible: 'Want a <b>structured reasoning graph</b> for existing solutions? Let MathWeaver AI build one.',
      ask_none: '<b>No answer yet.</b> Let MathWeaver AI generate an inline proof graph and full solution, saved to the library.',
      ai_workbench: 'Full AI workbench', no_ex_match: 'No matching exercises.',
      edit_ex: 'Edit exercise', add_sol: 'Add solution', del_ex: 'Delete exercise',
      unverify: 'Unverify', verify: 'Verify', publish: 'Publish', useful: 'Helpful',
      anonymous: 'Anonymous', solution_default: 'Solution', preview: 'Preview…',
      status_verified: 'Verified', status_published: 'Published', status_pending: 'Under review', status_none: 'No answer',
      kind_standard: 'Standard', kind_teacher: 'Teacher', kind_user: 'User', kind_ai: 'AI solution', kind_default: 'Solution',
      pending_ai: ' · AI · pending review',
      del_tb_title: 'Delete textbook', del_tb_msg: 'Delete "{title}" and all its chapters, exercises and solutions permanently?',
      del_tb_btn: 'Delete textbook', del_ex_msg: 'Delete this exercise and all its solutions permanently?',
      del_ex_title: 'Delete exercise', del_ex_btn: 'Delete exercise',
      del_ch_msg: 'Delete this chapter and all exercises/solutions inside permanently?',
      del_ch_title: 'Delete chapter', del_ch_btn: 'Delete chapter',
      del_sol_msg: 'Delete this solution permanently?', del_sol_title: 'Delete solution', del_sol_btn: 'Delete',
      edit_tb_dlg: 'Edit textbook', new_tb_dlg: 'New textbook',
      tb_dlg_sub: 'Basic textbook info. Add chapters and exercises on the textbook page after creation.',
      lbl_tb_title: 'Title', lbl_subject: 'Subject', lbl_edition: 'Edition', lbl_authors: 'Authors',
      lbl_publisher: 'Publisher', lbl_isbn: 'ISBN', lbl_hue: 'Cover hue 0–360', lbl_intro: 'Introduction',
      ph_tb_title: 'e.g. Mathematical Analysis (Vol. 1)', ph_edition: 'e.g. 4th ed.', uncategorized: '(Uncategorized)',
      new_subject: 'New subject name', create_tb: 'Create textbook', need_tb_title: 'Please enter a title',
      tb_saved: 'Textbook created', edit_ch: 'Edit chapter', add_ch: 'Add chapter',
      lbl_ch_no: 'Chapter no.', lbl_ch_title: 'Title', lbl_ch_start: 'Start page', lbl_ch_end: 'End page',
      ph_ch_no: 'e.g. Ch. 2', ph_ch_title: 'e.g. Area method & Pythagorean theorem',
      ch_deleted: 'Chapter deleted', edit_ex_dlg: 'Edit exercise', add_ex_dlg: 'Add exercise',
      lbl_ex_no: 'Exercise no.', lbl_ex_page: 'Page', lbl_ex_chapter: 'Chapter', lbl_ex_diff: 'Difficulty 1–5',
      lbl_ex_q: 'Stem (supports $LaTeX$, ![img](url), @[video](url))',
      lbl_ex_tags: 'Tags (comma-separated)', no_chapter: '(No chapter)',
      ph_ex_no: 'e.g. Ex. 2.3 #1', insert_media: 'Insert image/video', need_ex_q: 'Please enter the stem',
      add_sol_dlg: 'Add solution', lbl_sol_kind: 'Type', lbl_sol_author: 'Author',
      ph_sol_author: 'e.g. Teaching group / Ms. Li', lbl_sol_body: 'Content (Markdown · $LaTeX$ · media)',
      ph_sol_body: 'Write the full solution…', lbl_sol_preview: 'Live preview',
      sol_verified_chk: 'Mark as verified (publish as authoritative to all students)',
      pub_sol: 'Publish solution', need_sol_body: 'Please enter solution content', sol_published: 'Solution published',
      graph_panel: 'AI proof graph', zoom_out: 'Zoom out', zoom_in: 'Zoom in', zoom_fit: 'Fit window',
      graph_hint: 'Drag to pan · scroll to zoom · drag nodes to reposition',
      graph_ok: 'Logic validation passed', graph_warn: '{n} item(s) to review',
      graph_meta: '{nodes} nodes · {edges} edges · {layers} layers',
      expand_workbench: 'Open in AI workbench',
      ntype_goal: 'Goal', ntype_given: 'Given', ntype_axiom: 'Axiom', ntype_definition: 'Definition',
      ntype_hypothesis: 'Hypothesis', ntype_lemma: 'Lemma', ntype_theorem: 'Theorem', ntype_step: 'Step',
      ntype_claim: 'Claim', ntype_conclusion: 'Conclusion', ntype_construction: 'Construction', ntype_case: 'Case', ntype_result: 'Result',
      solutions_count: '{n} solution(s)', pending_count: '{n} pending',
      edit_chapter: 'Edit chapter', score_title: 'Score {score}', diff_title: 'Difficulty {d}/5',
    },
  };

  const LESSONS = {
    zh: {
      doc_title: '教案库 · MathWeaver',
      brand_tag: '导入 · 在线阅读 · 试题/知识点引用<br>连接教材、题库与 AI 解答',
      nav_list: '教案列表', nav_library: '教材题解库', nav_ai: 'MathWeaver AI 解题',
      lp_title: '教案库', lp_all: '全部教案', lp_edit: '编辑',
      import_lp: '导入教案', new_lp: '新建教案', ai_generate_lp: 'AI 生成教案',
      search_ph: '搜索标题 / 作者 / 标签…', search_read: '全文搜索…',
      filter_all: '全部', filter_published: '已发布', filter_draft: '草稿', filter_archived: '已下架',
      no_plans: '还没有教案。', no_plans_edit: '可新建、导入，或让 AI 生成一份教案草稿。',
      unlinked: '未关联教材', ro_banner: '当前为只读模式 — 编辑教案需要教师权限',
      del_lp_msg: '删除这篇教案后，其引用关系与全部历史版本将一并删除，且不可恢复。确定继续吗？',
      del_lp_title: '删除教案', del_lp_btn: '删除教案',
      lp_nf: '教案不存在', perm_denied: '编辑教案需要教师权限，请联系管理员授予后再试。', perm_title: '权限不足',
      import_parsing: '正在解析 {name} …', import_pdf_hint: 'PDF 会调用 AI 整理,可能需要十几秒',
      import_fail: '导入失败', import_preview: '导入预览 · 确认创建',
      import_note: '导入自 {name}', prev_sec: '上一节', next_sec: '下一节',
      toc_head: 'CONTENTS · 目录', no_toc: '无标题结构', no_heading: '(无标题)', empty_heading: '(空标题)',
      rail_back: '返回', outline_head: 'OUTLINE · 大纲',
      ex_detail: '题目详情', ex_nf: '题目不存在', kp_detail: '知识点 · {tag}',
      lbl_ex: '题目', no_match_ex: '暂无匹配题目', no_match_lp: '暂无',
      ref_invalid: '失效引用：{id}', ref_missing: '题库中不存在该题目',
      chip_question: '题目', chip_knowledge: '知识点', chip_video: '视频', chip_image: '图片',
      dirty: '未保存的更改', saved_at: '已保存 {time} · v{ver}',
      saved_ok: '上次保存 {time} · v{ver}', viewing_ver: '正在查看 v{ver} · 保存后成为 v{next}',
      refs_checking: '检查中…', refs_ok: '引用有效', refs_warn: '{n} 处待检查',
      refs_detail: '题目 {qn} · 知识点 {kn}', untitled: '无标题教案',
      lbl_author: '作者', lbl_grade: '年级', lbl_tags: '标签', lbl_subject: '学科', lbl_book: '教材', lbl_chapter: '章节',
      ph_author: '填写作者', ph_grade: '如:高一', ph_tags: '逗号分隔', opt_unlinked: '不关联',
      save_draft: '保存草稿', pub_save: '保存并发布', pub_update: '保存并更新发布',
      toolbar_body: '正文', toolbar_h1: '标题 1', toolbar_h2: '标题 2', toolbar_h3: '标题 3',
      font_sm: '小', font_default: '默认', font_lg: '大', font_xl: '超大', font_xxl: '特大',
      tb_bold: '加粗 (Ctrl+B)', tb_italic: '斜体 (Ctrl+I)', tb_strike: '删除线', tb_mark: '高亮重点',
      tb_code: '行内代码', tb_ul: '项目符号', tb_ol: '编号列表', tb_quote: '引用块',
      tb_undo: '撤销', tb_redo: '重做', tb_math: '公式', tb_image: '图片', tb_video: '视频',
      tb_exercise: '题目引用', tb_knowledge: '知识点', tb_font: '字号',
      outline_empty: '用工具栏的标题样式或输入「标题」后，这里会自动生成可点击、可排序的大纲。',
      move_up: '上移本节', move_down: '下移本节', math_dlg: '插入 / 编辑公式',
      math_err: '公式语法有误', need_formula: '请输入公式',
      insert_ex: '插入题目引用', insert_kp: '插入知识点引用', insert_video: '插入视频',
      pk_all_books: '全部教材', pk_search: '搜索题干 / 题号 / 标签…', pk_no_match: '无匹配题目',
      vid_hint: '上传本地视频(mp4 / webm…),或粘贴 YouTube / Bilibili / 视频直链。',
      vid_upload: '上传视频文件', vid_uploaded: '已上传 ✓ 点击插入', need_video: '请填写视频链接或上传文件',
      kp_ph: '输入知识点名称,或点击下方常用标签', kp_no_tags: '题库暂无标签', kp_insert: '插入',
      kp_new: '新建知识点', kp_save: '保存内容', kp_saved: '知识点已保存', kp_need_name: '请填写知识点名称',
      kp_content_head: '讲解内容', kp_content_ph: '定义、公式、要点、例题思路…支持 Markdown 与 $公式$',
      kp_content_prev_empty: '（预览：在下方输入，公式 $...$ 会实时渲染显示在这里）',
      kp_no_content: '暂无讲解内容', kp_desc: '知识点可独立维护讲解内容,并关联题库标签与教案引用。',
      kp_ask_ai: '问 AI 解释', kp_from_lib: '题库标签', kp_no_match: '无匹配知识点',
      kp_click_hint: '点击查看 / 编辑知识点', kp_insert_err: '无法插入:编辑器未就绪',
      kp_ai_prompt: '请系统讲解知识点「{tag}」:给出严格定义或定理陈述、核心公式、一个典型例题或证明思路、常见易错点。',
      status_published: '已发布', status_draft: '草稿', status_archived: '已下架',
      st_verified: '已验证', st_published: '已发布', st_pending: '审核中', st_none: '暂无答案',
      sol_ai: 'AI 解答', sol_standard: '标准解', sol_teacher: '教师解', sol_user: '用户解',
      sol_pending: '待复核', no_sol: '暂无答案，可在题库中问 AI。',
      kp_lessons: '引用此知识点的教案', kp_exercises: '匹配题目',
      btn_read: '阅读', btn_edit: '编辑', btn_archive: '下架', btn_publish: '发布', btn_delete: '删除',
      import_title: '导入教案', import_preview_title: '导入预览 · 确认创建',
      import_title_label: '教案标题', import_create_draft: '创建为草稿并编辑',
      ai_generate_title: 'AI 生成教案草稿', ai_generate_hint: '填写基本约束，AI 将生成可编辑的 Markdown 草稿，不会自动发布。',
      ai_topic: '教学主题', ai_topic_ph: '例如：用面积法理解勾股定理',
      ai_subject: '学科', ai_subject_ph: '例如：数学',
      ai_grade: '年级 / 学习阶段', ai_grade_ph: '例如：初二',
      ai_duration: '课时长度', ai_duration_ph: '例如：45 分钟',
      ai_objectives: '期望教学目标', ai_objectives_ph: '可选：希望学生掌握的知识、方法与能力',
      ai_requirements: '补充要求', ai_requirements_ph: '可选：课堂活动、教学风格、分层要求、需要避开的内容等',
      ai_generate_action: '生成草稿', ai_generating: '正在生成…',
      ai_generate_failed: '生成失败', ai_topic_required: '请填写教学主题',
      ai_preview_title: 'AI 草稿预览 · 确认创建', ai_preview_hint: 'AI 内容可能有误，请在编辑器中校对后再发布。',
      ai_create_draft: '创建草稿并编辑', ai_note: 'AI 生成草稿',
      ai_ref_custom: '手填参考题目（可选）', ai_ref_custom_hint: '直接在此粘贴/输入题目，AI 会把它们当作例题写进教案并据此提炼知识点。每空一行分隔为一道题。',
      ai_ref_custom_ph: '例如：\n1. 在直角三角形中，两直角边为 3 和 4，求斜边。\n\n2. 已知三边为 5、12、13，判断是否为直角三角形并说明理由。',
      ai_ref_questions: '从题库选题（可选）', ai_ref_hint: '从题库中挑选已有题目作为参考，AI 会在教案中以【题目:ID】引用。',
      ai_ref_search_ph: '搜索题干 / 题号 / 标签…', ai_ref_none: '尚未从题库选择题目',
      ai_flow_running: 'AI 正在分步思考并生成教案，过程如下：', ai_flow_back: '返回修改',
      ai_live_output: 'AI 实时输出', ai_live_waiting: '等待 AI 开始生成…',
      ai_used_resources: '本次已利用', ai_used_questions: '引用 {n} 道题目', ai_used_kps: '新增 {n} 个知识点',
      export_pdf: '导出 PDF', exporting_pdf: '正在生成 PDF…', export_pdf_fail: 'PDF 导出失败',
      parse_fail: '解析失败', refs_count: '处引用',
    },
    en: {
      doc_title: 'Lesson Plans · MathWeaver',
      brand_tag: 'Import · Read online · Exercise & knowledge refs<br>Links textbooks, library & AI solutions',
      nav_list: 'Lesson list', nav_library: 'Textbook library', nav_ai: 'MathWeaver AI',
      lp_title: 'Lesson plans', lp_all: 'All lesson plans', lp_edit: 'Edit',
      import_lp: 'Import lesson', new_lp: 'New lesson plan', ai_generate_lp: 'Generate with AI',
      search_ph: 'Search title / author / tags…', search_read: 'Full-text search…',
      filter_all: 'All', filter_published: 'Published', filter_draft: 'Draft', filter_archived: 'Archived',
      no_plans: 'No lesson plans yet.', no_plans_edit: 'Create, import, or ask AI to generate an editable draft.',
      unlinked: 'Not linked to a textbook', ro_banner: 'Read-only — teacher role required to edit lesson plans',
      del_lp_msg: 'Delete this lesson plan, all references and version history permanently?',
      del_lp_title: 'Delete lesson plan', del_lp_btn: 'Delete',
      lp_nf: 'Lesson plan not found', perm_denied: 'Editing requires teacher role. Contact an admin.',
      perm_title: 'Permission denied',
      import_parsing: 'Parsing {name}…', import_pdf_hint: 'PDF may take ~10s (AI formatting)',
      import_fail: 'Import failed', import_preview: 'Import preview · confirm',
      import_note: 'Imported from {name}', prev_sec: 'Previous section', next_sec: 'Next section',
      toc_head: 'CONTENTS', no_toc: 'No heading structure', no_heading: '(No title)', empty_heading: '(Empty)',
      rail_back: 'Back', outline_head: 'OUTLINE',
      ex_detail: 'Exercise detail', ex_nf: 'Exercise not found', kp_detail: 'Knowledge · {tag}',
      lbl_ex: 'Exercise', no_match_ex: 'No matching exercises', no_match_lp: 'None',
      ref_invalid: 'Invalid ref: {id}', ref_missing: 'Exercise not in library',
      chip_question: 'Exercise', chip_knowledge: 'Knowledge', chip_video: 'Video', chip_image: 'Image',
      dirty: 'Unsaved changes', saved_at: 'Saved {time} · v{ver}',
      saved_ok: 'Last saved {time} · v{ver}', viewing_ver: 'Viewing v{ver} · save to create v{next}',
      refs_checking: 'Checking…', refs_ok: 'References OK', refs_warn: '{n} to review',
      refs_detail: 'Exercises {qn} · Knowledge {kn}', untitled: 'Untitled lesson plan',
      lbl_author: 'Author', lbl_grade: 'Grade', lbl_tags: 'Tags', lbl_subject: 'Subject', lbl_book: 'Textbook', lbl_chapter: 'Chapter',
      ph_author: 'Author name', ph_grade: 'e.g. Grade 10', ph_tags: 'Comma-separated', opt_unlinked: 'Not linked',
      save_draft: 'Save draft', pub_save: 'Save & publish', pub_update: 'Save & update publish',
      toolbar_body: 'Body', toolbar_h1: 'Heading 1', toolbar_h2: 'Heading 2', toolbar_h3: 'Heading 3',
      font_sm: 'Small', font_default: 'Default', font_lg: 'Large', font_xl: 'Extra large', font_xxl: 'Huge',
      tb_bold: 'Bold (Ctrl+B)', tb_italic: 'Italic (Ctrl+I)', tb_strike: 'Strikethrough', tb_mark: 'Highlight',
      tb_code: 'Inline code', tb_ul: 'Bullet list', tb_ol: 'Numbered list', tb_quote: 'Block quote',
      tb_undo: 'Undo', tb_redo: 'Redo', tb_math: 'Formula', tb_image: 'Image', tb_video: 'Video',
      tb_exercise: 'Exercise ref', tb_knowledge: 'Knowledge ref', tb_font: 'Font size',
      outline_empty: 'Use heading styles in the toolbar — an interactive outline appears here.',
      move_up: 'Move section up', move_down: 'Move section down', math_dlg: 'Insert / edit formula',
      math_err: 'Invalid formula syntax', need_formula: 'Please enter a formula',
      insert_ex: 'Insert exercise reference', insert_kp: 'Insert knowledge reference', insert_video: 'Insert video',
      pk_all_books: 'All textbooks', pk_search: 'Search stem / no. / tags…', pk_no_match: 'No matches',
      vid_hint: 'Upload a local video (mp4/webm…) or paste YouTube / Bilibili / direct URL.',
      vid_upload: 'Upload video file', vid_uploaded: 'Uploaded ✓ click Insert', need_video: 'Enter a URL or upload a file',
      kp_ph: 'Type a knowledge tag, or pick below', kp_no_tags: 'No tags in library yet', kp_insert: 'Insert',
      kp_new: 'New knowledge point', kp_save: 'Save content', kp_saved: 'Knowledge point saved', kp_need_name: 'Enter a name',
      kp_content_head: 'Explanation', kp_content_ph: 'Definition, formulas, key points… Markdown and $math$ supported',
      kp_content_prev_empty: '(Preview: type below and $...$ math renders here live)',
      kp_no_content: 'No explanation yet', kp_desc: 'Maintain explanation content; links to library tags and lesson refs.',
      kp_ask_ai: 'Ask AI to explain', kp_from_lib: 'Library tag', kp_no_match: 'No matching knowledge points',
      kp_click_hint: 'Click to view / edit', kp_insert_err: 'Cannot insert: editor not ready',
      kp_ai_prompt: 'Explain knowledge point "{tag}": definition, core formulas, a typical example, common mistakes.',
      status_published: 'Published', status_draft: 'Draft', status_archived: 'Archived',
      st_verified: 'Verified', st_published: 'Published', st_pending: 'Under review', st_none: 'No answer',
      sol_ai: 'AI solution', sol_standard: 'Standard', sol_teacher: 'Teacher', sol_user: 'User',
      sol_pending: 'Pending review', no_sol: 'No answer — ask AI in the textbook library.',
      kp_lessons: 'Lesson plans referencing this tag', kp_exercises: 'Matching exercises',
      unnamed: 'Untitled lesson plan', version_hist: 'Version history',
      btn_read: 'Read', btn_edit: 'Edit', btn_archive: 'Archive', btn_publish: 'Publish', btn_delete: 'Delete',
      import_title: 'Import lesson', import_preview_title: 'Import preview · confirm',
      import_title_label: 'Title', import_create_draft: 'Create as draft & edit',
      ai_generate_title: 'Generate lesson draft with AI',
      ai_generate_hint: 'Provide the teaching constraints. AI returns editable Markdown and never publishes automatically.',
      ai_topic: 'Lesson topic', ai_topic_ph: 'e.g. Understanding the Pythagorean theorem through area',
      ai_subject: 'Subject', ai_subject_ph: 'e.g. Mathematics',
      ai_grade: 'Grade / learner level', ai_grade_ph: 'e.g. Grade 8',
      ai_duration: 'Duration', ai_duration_ph: 'e.g. 45 minutes',
      ai_objectives: 'Requested objectives', ai_objectives_ph: 'Optional: knowledge, methods, and abilities students should develop',
      ai_requirements: 'Additional requirements', ai_requirements_ph: 'Optional: activities, teaching style, differentiation, exclusions, etc.',
      ai_generate_action: 'Generate draft', ai_generating: 'Generating…',
      ai_generate_failed: 'Generation failed', ai_topic_required: 'Please enter a lesson topic',
      ai_preview_title: 'AI draft preview · confirm', ai_preview_hint: 'AI content may be inaccurate. Review it in the editor before publishing.',
      ai_create_draft: 'Create draft & edit', ai_note: 'AI-generated draft',
      ai_ref_custom: 'Custom reference questions (optional)', ai_ref_custom_hint: 'Paste/type questions here; AI writes them into the lesson as examples and derives knowledge points from them. Separate questions with a blank line.',
      ai_ref_custom_ph: 'e.g.\n1. In a right triangle the two legs are 3 and 4; find the hypotenuse.\n\n2. Sides are 5, 12, 13 — is it a right triangle? Explain.',
      ai_ref_questions: 'Pick from question bank (optional)', ai_ref_hint: 'Pick existing questions from the bank; AI cites them in the lesson via 【题目:ID】.',
      ai_ref_search_ph: 'Search stem / number / tag…', ai_ref_none: 'No bank questions selected yet',
      ai_flow_running: 'AI is thinking step by step and generating the lesson:', ai_flow_back: 'Back to edit',
      ai_live_output: 'AI live output', ai_live_waiting: 'Waiting for AI to start…',
      ai_used_resources: 'Used', ai_used_questions: '{n} question(s) cited', ai_used_kps: '{n} new knowledge point(s)',
      export_pdf: 'Export PDF', exporting_pdf: 'Generating PDF…', export_pdf_fail: 'PDF export failed',
      parse_fail: 'Parse failed', refs_count: 'refs',
    },
  };

  const dict = { zh: {}, en: {} };
  ['zh', 'en'].forEach(l => {
    Object.assign(dict[l], COMMON[l]);
    if (PAGE === 'library') Object.assign(dict[l], LIBRARY[l]);
    if (PAGE === 'lessons') Object.assign(dict[l], LESSONS[l]);
  });

  const MW = {
    PAGE,
    lang: (() => { const v = localStorage.getItem('mw_lang'); return v === 'zh' || v === 'en' ? v : 'en'; })(),
    _onLangChange: null,

    EN() { return this.lang === 'en'; },

    t(k, vars) {
      let s = dict[this.EN() ? 'en' : 'zh'][k] ?? dict.zh[k] ?? k;
      if (vars) Object.entries(vars).forEach(([key, val]) => {
        s = s.replace(new RegExp('\\{' + key + '\\}', 'g'), val);
      });
      return s;
    },

    roleLabel(role) {
      return this.t('role_' + (role || 'student')) || role;
    },

    applyLang() {
      document.documentElement.lang = this.EN() ? 'en' : 'zh-CN';
      document.title = this.t('doc_title');
      document.querySelectorAll('[data-i18n]').forEach(el => {
        el.textContent = this.t(el.dataset.i18n);
      });
      document.querySelectorAll('[data-i18n-html]').forEach(el => {
        el.innerHTML = this.t(el.dataset.i18nHtml);
      });
      document.querySelectorAll('[data-i18n-ph]').forEach(el => {
        el.placeholder = this.t(el.dataset.i18nPh);
      });
      document.querySelectorAll('[data-i18n-title]').forEach(el => {
        el.title = this.t(el.dataset.i18nTitle);
      });
      const seg = document.getElementById('langSeg');
      if (seg) seg.querySelectorAll('button').forEach(b => {
        b.classList.toggle('on', b.dataset.lang === this.lang);
      });
      const tl = document.querySelector('#themeToggle .tlabel');
      if (tl) tl.textContent = this.t('t_theme');
      if (typeof this._onLangChange === 'function') this._onLangChange();
    },

    async setLang(l) {
      this.lang = l === 'en' ? 'en' : 'zh';
      localStorage.setItem('mw_lang', this.lang);
      this.applyLang();
      try {
        await fetch('/api/settings', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ lang: this.lang }),
        });
      } catch (_) { /* ignore */ }
    },

    fillAccount(u) {
      if (!u) return;
      const av = document.getElementById('acctAv');
      const name = document.getElementById('acctName');
      const role = document.getElementById('acctRole');
      const setName = document.getElementById('setName');
      const setEmail = document.getElementById('setEmail');
      const setRole = document.getElementById('setRole');
      const label = this.roleLabel(u.role);
      const initial = (u.username || '?').trim().charAt(0).toUpperCase();
      if (av) av.textContent = initial;
      if (name) name.textContent = u.username;
      if (role) { role.textContent = label; role.className = 'rb ' + u.role; }
      if (setName) setName.textContent = u.username;
      if (setEmail) setEmail.textContent = u.email || '';
      if (setRole) { setRole.textContent = label; setRole.className = 'rb ' + u.role; }
    },

    injectSettingsUI() {
      if (document.getElementById('mwMask')) return;
      const css = document.createElement('style');
      css.textContent = `
.langSeg{display:flex;gap:8px}
.langSeg button{flex:1;border:1px solid var(--hair);background:var(--wash-soft);padding:9px;border-radius:10px;cursor:pointer;color:var(--ink2);font-size:13px;transition:.18s}
.langSeg button.on{background:var(--accent);border-color:var(--accent);color:#fff;font-weight:600}
#mwMask{position:fixed;inset:0;background:rgba(12,12,16,.4);backdrop-filter:blur(5px);display:none;align-items:center;justify-content:center;z-index:50;opacity:0;transition:opacity .3s}
[data-theme="dark"] #mwMask{background:rgba(0,0,0,.6)}
#mwMask.show{display:flex;opacity:1}
#mwDlg{background:var(--glass-strong);backdrop-filter:blur(24px);border:1px solid var(--glass-line);border-radius:18px;width:min(480px,92vw);padding:24px 26px;box-shadow:var(--shadow-lg);transform:scale(.94) translateY(10px);transition:transform .32s cubic-bezier(.22,1,.36,1)}
#mwMask.show #mwDlg{transform:none}
#mwDlg .dlg-head{display:flex;align-items:center;justify-content:space-between;margin-bottom:16px}
#mwDlg h2{font-size:19px;font-weight:700}
#mwDlg .dlg-x{border:none;background:none;cursor:pointer;color:var(--ink3);font-size:17px;padding:4px 8px;border-radius:8px}
#mwDlg .dlg-x:hover{color:var(--ink);background:var(--wash)}
#mwDlg label{display:block;font-size:12px;color:var(--ink2);margin:11px 0 5px}
#mwDlg .hint{font-size:11.5px;color:var(--ink3);margin-top:12px;line-height:1.6}
#mwDlg .btnrow{display:flex;gap:8px;margin-top:16px;flex-wrap:wrap;justify-content:flex-end}
#mwDlg .btn{padding:8px 15px;border:1px solid var(--hair);background:var(--surface-2);color:var(--accent-deep);border-radius:10px;cursor:pointer;font-size:13px}
#mwDlg .btn.primary{background:var(--accent);color:#fff;border-color:var(--accent)}
#mwDlg .btn.danger{color:var(--err);margin-right:auto}`;
      document.head.appendChild(css);

      const mask = document.createElement('div');
      mask.id = 'mwMask';
      mask.innerHTML = `<div id="mwDlg">
        <div class="dlg-head"><h2 data-i18n="set_title">设置</h2><button class="dlg-x" id="mwDlgClose" title="Close">✕</button></div>
        <label data-i18n="set_lang">界面语言 / Language</label>
        <div class="langSeg" id="langSeg"><button type="button" data-lang="zh">中文</button><button type="button" data-lang="en">English</button></div>
        <label data-i18n="set_account">账号</label>
        <div style="border:1px solid var(--hair);border-radius:12px;padding:12px 14px;background:var(--surface-2)">
          <div style="font-size:14px;font-weight:600" id="setName">—</div>
          <div style="font-size:12px;color:var(--ink3);font-family:var(--mono);margin-top:3px" id="setEmail">—</div>
          <div style="margin-top:7px"><span class="rb student" id="setRole">—</span></div>
        </div>
        <p class="hint" data-i18n="set_hint_user">LLM 配置由管理员在后台管理。</p>
        <div class="btnrow">
          <button class="btn danger" id="mwDlgLogout" data-i18n="btn_logout">退出登录</button>
          <button class="btn" id="mwDlgCancel" data-i18n="btn_cancel">取消</button>
          <button class="btn primary" id="mwDlgSave" data-i18n="btn_save">保存</button>
        </div></div>`;
      document.body.appendChild(mask);

      const close = () => mask.classList.remove('show');
      document.getElementById('mwDlgClose').onclick = close;
      document.getElementById('mwDlgCancel').onclick = close;
      document.getElementById('mwDlgSave').onclick = async () => {
        await MW.setLang(MW.lang);
        close();
      };
      document.getElementById('mwDlgLogout').onclick = () => window.MW_AUTH && window.MW_AUTH.logout();
      document.getElementById('langSeg').querySelectorAll('button').forEach(b => {
        b.onclick = () => { MW.lang = b.dataset.lang; MW.applyLang(); };
      });
      document.addEventListener('keydown', e => {
        if (e.key === 'Escape' && mask.classList.contains('show')) close();
      });
    },

    init(opts) {
      opts = opts || {};
      this._onLangChange = opts.onLangChange || null;
      this.injectSettingsUI();
      const openBtn = document.getElementById('openSettings');
      if (openBtn) openBtn.onclick = () => {
        if (window.MW_AUTH && window.MW_AUTH.me) this.fillAccount(window.MW_AUTH.me);
        this.applyLang();
        document.getElementById('mwMask').classList.add('show');
      };
      fetch('/api/settings').then(r => r.json()).then(s => {
        if (s.lang && (s.lang === 'en' || s.lang === 'zh') && s.lang !== this.lang) {
          this.lang = s.lang;
          localStorage.setItem('mw_lang', this.lang);
        }
        this.applyLang();
      }).catch(() => this.applyLang());
    },
  };

  window.MW = MW;
  window.t = (k, v) => MW.t(k, v);
  window.EN = () => MW.EN();
})();
