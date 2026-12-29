/**
 * Schulmanager Schedule Card for Home Assistant
 * 
 * A modern, responsive schedule card with multiple view modes.
 * Fixed version with proper column flow and real sensor data support.
 * 
 * Features:
 * - Multiple view modes: weekly_matrix, weekly_list, daily_list, compact
 * - Responsive design with Home Assistant grid system integration
 * - Dynamic text sizing based on available space
 * - Proper break/pause visualization
 * - Full subject names with abbreviation fallback
 * - Teacher names with abbreviation fallback
 * - Substitution and change highlighting
 * - ResizeObserver for dynamic column sizing
 * - Real sensor data integration with explicit empty states
 * 
 * @version 3.1.0
 * @author Fixed for column flow and sensor data
 */

// Translation key of the integration's "This week" sensor (const.SENSOR_THIS_WEEK).
const WEEK_TRANSLATION_KEY = 'lessons_this_week';

class SchulmanagerScheduleCard extends HTMLElement {
  constructor() {
    super();
    this._config = null;
    this._hass = null;
    this._scheduleData = [];
    this._isInitialized = false;
    this._renderTimeout = null;
    this._resizeObserver = null;
    this._resizeTimeout = null;
    
    // Set up ResizeObserver to detect column changes
    this._setupResizeObserver();
    
    console.log('🎯 Schulmanager Schedule Card v3.1.0 - Constructor initialized');
  }

  /**
   * Setup ResizeObserver to detect Home Assistant column changes
   */
  _setupResizeObserver() {
    if (typeof ResizeObserver !== 'undefined') {
      this._resizeObserver = new ResizeObserver((entries) => {
        // Debounce resize events
        if (this._resizeTimeout) {
          clearTimeout(this._resizeTimeout);
        }
        this._resizeTimeout = setTimeout(() => {
          this._updateColumnSize();
        }, 100);
      });
    }
  }

  /**
   * Start observing for resize changes
   */
  _startResizeObserving() {
    if (this._resizeObserver && this.parentElement) {
      // Observe parent elements for size changes
      let element = this.parentElement;
      let levels = 0;
      while (element && levels < 5) {
        this._resizeObserver.observe(element);
        element = element.parentElement;
        levels++;
      }
    }
  }

  /**
   * Stop observing for resize changes
   */
  _stopResizeObserving() {
    if (this._resizeObserver) {
      this._resizeObserver.disconnect();
    }
  }

  /**
   * Suggested configuration for the card picker: the first "This week" sensor.
   * @param {Object} hass - Home Assistant object
   */
  static getStubConfig(hass) {
    const week = Object.values((hass && hass.entities) || {}).find(entry =>
      entry.platform === 'schulmanager_online' && entry.translation_key === WEEK_TRANSLATION_KEY);
    return { entity: week ? week.entity_id : '' };
  }

  /**
   * Set the card configuration
   * @param {Object} config - Card configuration
   */
  setConfig(config) {
    if (!config.entity) {
      throw new Error('You need to define an entity');
    }

    this._config = {
      // Default configuration
      view: 'weekly_matrix',
      title: 'Schedule',
      show_header: true,
      show_breaks: true,
      highlight_current: true,
      highlight_changes: true,
      color_scheme: 'default',
      time_format: '24h',
      language: 'de',
      max_days: 7,
      column_size: null, // Will be auto-detected from HA grid
      // Override with user config
      ...config
    };

    this._scheduleEntityIds = [];
    if (this._hass) {
      this._scheduleEntityIds = this._resolveScheduleEntities();
      this._scheduleData = this._extractScheduleData();
    }
    this._isInitialized = true;
    this._scheduleRender();
  }

  /**
   * Set Home Assistant object and trigger update
   * @param {Object} hass - Home Assistant object
   */
  set hass(hass) {
    const oldHass = this._hass;
    this._hass = hass;
    if (!this._config) return;
    
    // Update column size first
    this._updateColumnSize();
    
    // The entity registry changed (or this is the first hass): look the sources up again
    if (!oldHass || oldHass.entities !== hass.entities) {
      this._scheduleEntityIds = this._resolveScheduleEntities();
      this._scheduleData = this._extractScheduleData();
    } else if (this._hasRelevantChanges(oldHass, hass)) {
      this._scheduleData = this._extractScheduleData();
      this._scheduleRender();
    }
  }

  /**
   * Check if there are relevant changes in Home Assistant state
   * @param {Object} oldHass - Previous Home Assistant object
   * @param {Object} newHass - New Home Assistant object
   * @returns {boolean} True if relevant changes detected
   */
  _hasRelevantChanges(oldHass, newHass) {
    if (!oldHass) return true;

    const entityIds = new Set([this._config.entity, ...this._scheduleEntityIds]);
    return [...entityIds].some(entityId => {
      const oldEntity = oldHass.states[entityId];
      const newEntity = newHass.states[entityId];

      if (oldEntity === newEntity) return false;
      if (!oldEntity || !newEntity) return true;
      return oldEntity.state !== newEntity.state ||
        JSON.stringify(oldEntity.attributes) !== JSON.stringify(newEntity.attributes);
    });
  }

  /**
   * Update column size from Home Assistant grid system with enhanced detection
   */
  _updateColumnSize() {
    try {
      let columnSize = null;
      
      // Method 1: Try to get column-size from parent elements using CSS properties
      let element = this.parentElement;
      while (element && !columnSize) {
        if (element.style && element.style.getPropertyValue('--column-size')) {
          columnSize = parseInt(element.style.getPropertyValue('--column-size'));
          break;
        }
        
        // Method 2: Style attribute parsing
        const styleAttr = element.getAttribute('style');
        if (styleAttr) {
          const match = styleAttr.match(/--column-size:\s*(\d+)/);
          if (match) {
            columnSize = parseInt(match[1]);
            break;
          }
        }
        
        // Method 3: Check computed styles
        try {
          const computedStyle = window.getComputedStyle(element);
          const computedColumnSize = computedStyle.getPropertyValue('--column-size');
          if (computedColumnSize && computedColumnSize !== '') {
            columnSize = parseInt(computedColumnSize);
            break;
          }
        } catch (e) {
          // Ignore errors in computed style access
        }
        
        element = element.parentElement;
      }
      
      // Method 4: Try using closest() to find element with column-size
      if (!columnSize) {
        try {
          const parentElement = this.closest('[style*="--column-size"]');
          if (parentElement) {
            const style = parentElement.getAttribute('style');
            const columnMatch = style.match(/--column-size:\s*(\d+)/);
            if (columnMatch) {
              columnSize = parseInt(columnMatch[1]);
            }
          }
        } catch (e) {
          // Ignore errors
        }
      }
      
      // Fallback: use config or default
      if (!columnSize) {
        columnSize = this._config.column_size || this._getDefaultColumnSize();
      }
      
      // Apply column size and trigger re-render if changed
      const currentColumnSize = parseInt(this.style.getPropertyValue('--column-size'));
      if (currentColumnSize !== columnSize) {
        this.style.setProperty('--column-size', columnSize);
        console.log(`🔧 Column size updated: ${currentColumnSize} → ${columnSize}`);
        
        // Schedule re-render to update responsive elements
        this._scheduleRender();
      }
      
    } catch (error) {
      console.error('🔧 Error updating column size:', error);
    }
  }

  /**
   * Get default column size based on view mode
   * @returns {number} Default column size
   */
  _getDefaultColumnSize() {
    switch (this._config.view) {
      case 'weekly_matrix': return 12;
      case 'weekly_list': return 8;
      case 'daily_list': return 6;
      case 'compact': return 4;
      default: return 8;
    }
  }

  /**
   * The entities to read lessons from: the configured one first, then the
   * "This week" sensor of the same student, found through the entity registry
   * (device and translation key), never by guessing entity IDs.
   * @returns {string[]} Entity IDs in priority order
   */
  _resolveScheduleEntities() {
    const configured = this._config.entity;
    const ids = [configured];
    const registry = (this._hass && this._hass.entities) || {};
    const entry = registry[configured];
    if (entry && entry.platform === 'schulmanager_online' && entry.device_id &&
        entry.translation_key !== WEEK_TRANSLATION_KEY) {
      const week = Object.values(registry).find(other =>
        other.platform === 'schulmanager_online' &&
        other.device_id === entry.device_id &&
        other.translation_key === WEEK_TRANSLATION_KEY);
      if (week) ids.push(week.entity_id);
    }
    return ids;
  }

  _isUnavailable(entity) {
    return entity.state === 'unavailable' || entity.state === 'unknown';
  }

  /**
   * Use the first available source with usable lessons in the existing priority order.
   */
  _extractScheduleData() {
    for (const entityId of this._scheduleEntityIds) {
      const sensor = this._hass.states[entityId];
      if (!sensor?.attributes || this._isUnavailable(sensor)) continue;

      for (const attrName of ['lessons', 'schedule', 'data', 'items']) {
        const lessons = sensor.attributes[attrName];
        if (!Array.isArray(lessons)) continue;

        const parsedLessons = lessons.map(lesson => this._parseLesson(lesson)).filter(Boolean);
        if (parsedLessons.length > 0) return parsedLessons;
      }
    }

    return [];
  }

  _parseLesson(lesson) {
    if (!lesson || typeof lesson !== 'object') return null;

    const day = this._convertDateToDay(lesson.date);
    const subject = lesson.subject || lesson.name || lesson.title;
    if (!day || typeof subject !== 'string' || subject === 'Unknown') return null;

    return {
      day,
      hour: this._parseHour(lesson),
      subject,
      subject_abbreviation: lesson.subject_abbreviation || lesson.abbreviation || lesson.short ||
        this._createAbbreviation(lesson.subject || lesson.name),
      teacher: this._getTeacherName(lesson),
      teacher_abbreviation: lesson.teacher_abbreviation || lesson.teacher_short || lesson.teacher || '',
      room: lesson.room || lesson.classroom || lesson.location || '',
      time: lesson.time || lesson.period || '',
      type: lesson.type || lesson.kind || 'regularLesson',
      is_substitution: lesson.is_substitution || lesson.substitution || lesson.is_replacement || false,
      comment: lesson.comment || lesson.note || lesson.remark || ''
    };
  }

  /**
   * Extract teacher name from lesson data
   * @param {Object} lesson - Lesson data
   * @returns {string} Teacher name
   */
  _getTeacherName(lesson) {
    if (typeof lesson.teacher_firstname === 'string' && lesson.teacher_firstname &&
        typeof lesson.teacher_lastname === 'string' && lesson.teacher_lastname) {
      return `${lesson.teacher_firstname} ${lesson.teacher_lastname}`;
    }
    
    return lesson.teacher || lesson.teacher_name || lesson.instructor || '';
  }

  /**
   * Convert date string to day name
   * @param {string} dateStr - Date string
   * @returns {string|null} Day name
   */
  _convertDateToDay(dateStr) {
    if (!dateStr || (typeof dateStr !== 'string' && typeof dateStr !== 'number')) return null;

    const date = new Date(dateStr);
    const days = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
    return days[date.getDay()];
  }

  /**
   * Parse hour from lesson data
   * @param {Object} lesson - Lesson data
   * @returns {number|null} Hour number
   */
  _parseHour(lesson) {
    // Try different hour fields
    const hourFields = ['hour', 'class_hour', 'period', 'period_number'];
    
    for (const field of hourFields) {
      const value = lesson[field];
      if ((typeof value === 'string' || typeof value === 'number') && value && !isNaN(value)) {
        const hour = parseInt(value);
        if (Number.isFinite(hour)) return hour;
      }
    }
    
    // Try to extract from time string
    if (typeof lesson.time === 'string') {
      const match = lesson.time.match(/(\d+)/);
      if (match) {
        return parseInt(match[1]);
      }
    }
    
    return null;
  }

  /**
   * Create abbreviation from subject name
   * @param {string} subject - Subject name
   * @returns {string} Abbreviation
   */
  _createAbbreviation(subject) {
    if (typeof subject !== 'string') return '';
    
    // Split by spaces and take first letter of each word
    return subject
      .split(' ')
      .map(word => word.charAt(0).toUpperCase())
      .join('')
      .substring(0, 4); // Max 4 characters
  }

  // Escape external values before inserting them into HTML text or quoted attributes.
  _escapeHtml(value) {
    if (typeof value !== 'string' && typeof value !== 'number') return '';
    const entities = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
    return String(value).replace(/[&<>"']/g, character => entities[character]);
  }

  /**
   * Schedule a render with debouncing
   */
  _scheduleRender() {
    if (this._renderTimeout) {
      clearTimeout(this._renderTimeout);
    }
    
    this._renderTimeout = setTimeout(() => {
      this._render();
    }, 50);
  }

  /**
   * Render the card
   */
  _render() {
    if (!this._isInitialized) return;
    
    try {
      this.innerHTML = `
        <ha-card>
          <div class="card-content">
            ${this._renderContent()}
          </div>
        </ha-card>
        <style>
          ${this._getStyles()}
        </style>
      `;
      
      // Start resize observing after render
      setTimeout(() => {
        this._startResizeObserving();
      }, 100);
      
      console.log('🔧 Card rendered successfully');
      
    } catch (error) {
      console.error('🔧 Error rendering card:', error);
      this.innerHTML = `
        <ha-card>
          <div class="card-content error">
            <div class="error-message">
              <h3>Error rendering schedule card</h3>
              <p>${this._escapeHtml(error.message)}</p>
              <small>Check the browser console for more details</small>
            </div>
          </div>
        </ha-card>
        <style>
          .error-message {
            padding: 16px;
            background: var(--error-color, #ff5252);
            color: white;
            border-radius: 4px;
            text-align: center;
          }
        </style>
      `;
    }
  }

  /**
   * Render content based on current state
   */
  _renderContent() {
    if (!this._config) {
      return '<div class="error">Configuration required</div>';
    }
    
    if (!this._hass) {
      return '<div class="loading">Loading Home Assistant...</div>';
    }
    
    const configuredEntity = this._hass.states[this._config.entity];
    const entityId = this._escapeHtml(this._config.entity);
    let notice = '';
    if (!configuredEntity) {
      notice = `<div class="no-data" role="status">Configured entity "${entityId}" was not found.</div>`;
    } else if (this._isUnavailable(configuredEntity)) {
      notice = `<div class="no-data" role="status">Configured entity "${entityId}" is unavailable.</div>`;
    }

    if (this._scheduleData.length === 0) {
      return notice || '<div class="no-data" role="status">No lessons available.</div>';
    }

    return notice + this._renderView();
  }

  _renderView() {
    switch (this._config.view) {
      case 'weekly_list':
        return this._renderWeeklyList();
      case 'daily_list':
        return this._renderDailyList();
      case 'compact':
        return this._renderCompact();
      default:
        return this._renderWeeklyMatrix();
    }
  }

  /**
   * Render weekly matrix view
   * @returns {string} HTML content
   */
  _renderWeeklyMatrix() {
    const lessonsByDay = this._groupLessonsByDayAndHour();
    const timeSlots = this._getTimeSlots();
    const days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'];
    
    let html = `
      <div class="schedule-header">
        <h2>${this._escapeHtml(this._config.title)}</h2>
        <div class="week-info">${this._getCurrentWeek()}</div>
      </div>
      <div class="weekly-matrix">
        <div class="time-column">
          <div class="time-header">Time</div>
    `;
    
    timeSlots.forEach(hour => {
      html += `<div class="time-slot" data-hour="${this._escapeHtml(hour)}">${this._escapeHtml(hour)}.</div>`;
    });
    
    html += '</div>';
    
    days.forEach(day => {
      html += `
        <div class="day-column">
          <div class="day-header">${day}</div>
      `;
      
      timeSlots.forEach(hour => {
        const lesson = lessonsByDay[day] && lessonsByDay[day][hour];
        html += this._renderMatrixCell(lesson, day, hour);
      });
      
      html += '</div>';
    });
    
    html += '</div>';
    return html;
  }

  /**
   * Render a matrix cell
   * @param {Object|null} lesson - Lesson data
   * @param {string} day - Day name
   * @param {number} hour - Hour number
   * @returns {string} HTML content
   */
  _renderMatrixCell(lesson, day, hour) {
    if (!lesson) {
      return `<div class="lesson-cell empty" data-day="${day}" data-hour="${this._escapeHtml(hour)}"></div>`;
    }
    
    const classes = ['lesson-cell'];
    if (lesson.is_substitution) classes.push('substitution');
    if (lesson.type === 'break') classes.push('break');
    
    return `
      <div class="${classes.join(' ')}" data-day="${day}" data-hour="${this._escapeHtml(hour)}">
        <div class="lesson-subject">
          <span class="full-name">${this._escapeHtml(lesson.subject)}</span>
          <span class="abbreviation">${this._escapeHtml(lesson.subject_abbreviation)}</span>
        </div>
        <div class="lesson-teacher">
          <span class="full-name">${this._escapeHtml(lesson.teacher)}</span>
          <span class="abbreviation">${this._escapeHtml(lesson.teacher_abbreviation)}</span>
        </div>
        <div class="lesson-room">${this._escapeHtml(lesson.room)}</div>
        ${lesson.comment ? `<div class="lesson-comment">${this._escapeHtml(lesson.comment)}</div>` : ''}
      </div>
    `;
  }

  /**
   * Group lessons by day and hour
   * @returns {Object} Lessons grouped by day and hour
   */
  _groupLessonsByDayAndHour() {
    const grouped = {};
    
    this._scheduleData.forEach(lesson => {
      if (!grouped[lesson.day]) {
        grouped[lesson.day] = {};
      }
      if (lesson.hour) {
        grouped[lesson.day][lesson.hour] = lesson;
      }
    });
    
    return grouped;
  }

  /**
   * Get available time slots
   * @returns {Array} Time slots
   */
  _getTimeSlots() {
    const slots = new Set();
    this._scheduleData.forEach(lesson => {
      if (lesson.hour) {
        slots.add(lesson.hour);
      }
    });
    
    const sortedSlots = Array.from(slots).sort((a, b) => a - b);
    
    // If no real data, return default slots
    if (sortedSlots.length === 0) {
      return [1, 2, 3, 4, 5, 6];
    }
    
    return sortedSlots;
  }

  /**
   * Get current week info
   * @returns {string} Week info
   */
  _getCurrentWeek() {
    const now = new Date();
    const monday = new Date(now.setDate(now.getDate() - now.getDay() + 1));
    const sunday = new Date(monday);
    sunday.setDate(monday.getDate() + 6);
    
    const formatDate = (date) => {
      return date.toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit' });
    };
    
    return `Week ${formatDate(monday)} - ${formatDate(sunday)}`;
  }

  /**
   * Render weekly list view
   * @returns {string} HTML content
   */
  _renderWeeklyList() {
    const lessonsByDay = this._groupLessonsByDay();
    const days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'];
    
    let html = `
      <div class="schedule-header">
        <h2>${this._escapeHtml(this._config.title)}</h2>
        <div class="week-info">${this._getCurrentWeek()}</div>
      </div>
      <div class="weekly-list">
    `;
    
    days.forEach(day => {
      const lessons = lessonsByDay[day] || [];
      html += `
        <div class="day-section">
          <h3 class="day-title">${day}</h3>
          <div class="day-lessons">
      `;
      
      if (lessons.length === 0) {
        html += '<div class="no-lessons">No lessons</div>';
      } else {
        lessons.forEach(lesson => {
          html += this._renderLessonCard(lesson);
        });
      }
      
      html += '</div></div>';
    });
    
    html += '</div>';
    return html;
  }

  /**
   * Group lessons by day
   * @returns {Object} Lessons grouped by day
   */
  _groupLessonsByDay() {
    const grouped = {};
    
    this._scheduleData.forEach(lesson => {
      if (!grouped[lesson.day]) {
        grouped[lesson.day] = [];
      }
      grouped[lesson.day].push(lesson);
    });
    
    // Sort lessons by hour within each day
    Object.keys(grouped).forEach(day => {
      grouped[day].sort((a, b) => (a.hour || 0) - (b.hour || 0));
    });
    
    return grouped;
  }

  /**
   * Render a lesson card
   * @param {Object} lesson - Lesson data
   * @returns {string} HTML content
   */
  _renderLessonCard(lesson) {
    const classes = ['lesson-card'];
    if (lesson.is_substitution) classes.push('substitution');
    
    return `
      <div class="${classes.join(' ')}">
        <div class="lesson-time">${this._escapeHtml(lesson.time || lesson.hour + '.')}</div>
        <div class="lesson-info">
          <div class="lesson-subject">
            <span class="full-name">${this._escapeHtml(lesson.subject)}</span>
            <span class="abbreviation">${this._escapeHtml(lesson.subject_abbreviation)}</span>
          </div>
          <div class="lesson-details">
            <span class="teacher">
              <span class="full-name">${this._escapeHtml(lesson.teacher)}</span>
              <span class="abbreviation">${this._escapeHtml(lesson.teacher_abbreviation)}</span>
            </span>
            ${lesson.room ? `<span class="room">${this._escapeHtml(lesson.room)}</span>` : ''}
          </div>
          ${lesson.comment ? `<div class="comment">${this._escapeHtml(lesson.comment)}</div>` : ''}
        </div>
      </div>
    `;
  }

  /**
   * Render daily list view
   * @returns {string} HTML content
   */
  _renderDailyList() {
    const today = new Date().toLocaleDateString('en-US', { weekday: 'long' });
    const todayLessons = this._scheduleData.filter(lesson => lesson.day === today);
    
    let html = `
      <div class="schedule-header">
        <h2>${this._escapeHtml(this._config.title)}</h2>
        <div class="day-info">Today - ${today}</div>
      </div>
      <div class="daily-list">
    `;
    
    if (todayLessons.length === 0) {
      html += '<div class="no-lessons">No lessons today</div>';
    } else {
      todayLessons
        .sort((a, b) => (a.hour || 0) - (b.hour || 0))
        .forEach(lesson => {
          html += this._renderLessonItem(lesson);
        });
    }
    
    html += '</div>';
    return html;
  }

  /**
   * Render a lesson item
   * @param {Object} lesson - Lesson data
   * @returns {string} HTML content
   */
  _renderLessonItem(lesson) {
    const classes = ['lesson-item'];
    if (lesson.is_substitution) classes.push('substitution');
    
    return `
      <div class="${classes.join(' ')}">
        <div class="lesson-time">${this._escapeHtml(lesson.time || lesson.hour + '.')}</div>
        <div class="lesson-content">
          <div class="subject-teacher">
            <span class="subject">
              <span class="full-name">${this._escapeHtml(lesson.subject)}</span>
              <span class="abbreviation">${this._escapeHtml(lesson.subject_abbreviation)}</span>
            </span>
            <span class="teacher">
              <span class="full-name">${this._escapeHtml(lesson.teacher)}</span>
              <span class="abbreviation">${this._escapeHtml(lesson.teacher_abbreviation)}</span>
            </span>
          </div>
          ${lesson.room ? `<div class="room">${this._escapeHtml(lesson.room)}</div>` : ''}
          ${lesson.comment ? `<div class="comment">${this._escapeHtml(lesson.comment)}</div>` : ''}
        </div>
      </div>
    `;
  }

  /**
   * Render compact view
   * @returns {string} HTML content
   */
  _renderCompact() {
    const today = new Date().toLocaleDateString('en-US', { weekday: 'long' });
    const todayLessons = this._scheduleData.filter(lesson => lesson.day === today);
    const nextLessons = todayLessons.slice(0, 3);
    
    let html = `
      <div class="compact-header">
        <h3>${this._escapeHtml(this._config.title)}</h3>
      </div>
      <div class="compact-lessons">
    `;
    
    if (nextLessons.length === 0) {
      html += '<div class="no-lessons">No lessons</div>';
    } else {
      nextLessons.forEach(lesson => {
        const classes = ['compact-lesson'];
        if (lesson.is_substitution) classes.push('substitution');
        
        html += `
          <div class="${classes.join(' ')}">
            <span class="time">${this._escapeHtml(lesson.time || lesson.hour + '.')}</span>
            <span class="subject">${this._escapeHtml(lesson.subject_abbreviation || lesson.subject)}</span>
            <span class="teacher">${this._escapeHtml(lesson.teacher_abbreviation || lesson.teacher)}</span>
            ${lesson.room ? `<span class="room">${this._escapeHtml(lesson.room)}</span>` : ''}
          </div>
        `;
      });
    }
    
    html += '</div>';
    return html;
  }

  /**
   * Get styles for the card with responsive column-based sizing
   * @returns {string} CSS styles
   */
  _getStyles() {
    return `
      ha-card {
        --column-size: var(--column-size, 8);
        overflow: hidden;
      }

      .card-content {
        padding: 16px;
      }

      .schedule-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 16px;
        padding-bottom: 8px;
        border-bottom: 2px solid var(--divider-color);
      }

      .schedule-header h2 {
        margin: 0;
        color: var(--primary-text-color);
        font-size: calc(var(--column-size) * 0.15rem + 1rem);
      }

      .week-info, .day-info {
        font-size: calc(var(--column-size) * 0.1rem + 0.8rem);
        color: var(--secondary-text-color);
      }

      /* Weekly Matrix View */
      .weekly-matrix {
        display: grid;
        grid-template-columns: auto repeat(5, 1fr);
        gap: 2px;
        background: var(--divider-color);
        border-radius: 4px;
        overflow: hidden;
      }

      .time-column, .day-column {
        display: flex;
        flex-direction: column;
      }

      .time-header, .day-header {
        background: var(--primary-color);
        color: var(--text-primary-color);
        padding: calc(var(--column-size) * 0.5px + 8px);
        text-align: center;
        font-weight: bold;
        font-size: calc(var(--column-size) * 0.08rem + 0.75rem);
      }

      .time-slot {
        background: var(--card-background-color);
        padding: calc(var(--column-size) * 0.5px + 8px);
        text-align: center;
        font-size: calc(var(--column-size) * 0.06rem + 0.7rem);
        border-bottom: 1px solid var(--divider-color);
        display: flex;
        align-items: center;
        justify-content: center;
        min-height: calc(var(--column-size) * 2px + 40px);
      }

      .lesson-cell {
        background: var(--card-background-color);
        padding: calc(var(--column-size) * 0.3px + 4px);
        border-bottom: 1px solid var(--divider-color);
        min-height: calc(var(--column-size) * 2px + 40px);
        display: flex;
        flex-direction: column;
        justify-content: center;
        position: relative;
      }

      .lesson-cell.empty {
        background: var(--disabled-text-color);
        opacity: 0.1;
      }

      .lesson-cell.substitution {
        background: var(--warning-color);
        color: var(--text-primary-color);
      }

      .lesson-cell.break {
        background: var(--info-color);
        color: var(--text-primary-color);
      }

      /* Responsive text display based on column size */
      .lesson-subject, .lesson-teacher {
        font-size: calc(var(--column-size) * 0.08rem + 0.65rem);
        line-height: 1.2;
        margin-bottom: 2px;
      }

      .lesson-subject .full-name,
      .lesson-teacher .full-name {
        display: var(--column-size) >= 8 ? inline : none;
      }

      .lesson-subject .abbreviation,
      .lesson-teacher .abbreviation {
        display: var(--column-size) < 8 ? inline : none;
      }

      .lesson-room {
        font-size: calc(var(--column-size) * 0.06rem + 0.6rem);
        color: var(--secondary-text-color);
        display: var(--column-size) >= 6 ? block : none;
      }

      .lesson-comment {
        font-size: calc(var(--column-size) * 0.05rem + 0.55rem);
        color: var(--accent-color);
        font-style: italic;
        display: var(--column-size) >= 10 ? block : none;
      }

      /* Weekly List View */
      .weekly-list {
        display: flex;
        flex-direction: column;
        gap: 16px;
      }

      .day-section {
        background: var(--card-background-color);
        border-radius: 8px;
        padding: 12px;
        border: 1px solid var(--divider-color);
      }

      .day-title {
        margin: 0 0 12px 0;
        color: var(--primary-color);
        font-size: calc(var(--column-size) * 0.1rem + 1rem);
        border-bottom: 1px solid var(--divider-color);
        padding-bottom: 4px;
      }

      .day-lessons {
        display: flex;
        flex-direction: column;
        gap: 8px;
      }

      .lesson-card {
        display: flex;
        gap: 12px;
        padding: 8px;
        background: var(--secondary-background-color);
        border-radius: 4px;
        border-left: 3px solid var(--primary-color);
      }

      .lesson-card.substitution {
        border-left-color: var(--warning-color);
        background: var(--warning-color);
        color: var(--text-primary-color);
      }

      .lesson-time {
        font-weight: bold;
        min-width: 60px;
        font-size: calc(var(--column-size) * 0.08rem + 0.8rem);
      }

      .lesson-info {
        flex: 1;
      }

      .lesson-details {
        display: flex;
        gap: 12px;
        margin-top: 4px;
        font-size: calc(var(--column-size) * 0.07rem + 0.75rem);
        color: var(--secondary-text-color);
      }

      /* Daily List View */
      .daily-list {
        display: flex;
        flex-direction: column;
        gap: 12px;
      }

      .lesson-item {
        display: flex;
        gap: 16px;
        padding: 12px;
        background: var(--secondary-background-color);
        border-radius: 6px;
        border-left: 4px solid var(--primary-color);
      }

      .lesson-item.substitution {
        border-left-color: var(--warning-color);
        background: var(--warning-color);
        color: var(--text-primary-color);
      }

      .lesson-content {
        flex: 1;
      }

      .subject-teacher {
        display: flex;
        justify-content: space-between;
        margin-bottom: 4px;
      }

      .subject {
        font-weight: bold;
        font-size: calc(var(--column-size) * 0.1rem + 0.9rem);
      }

      .teacher {
        font-size: calc(var(--column-size) * 0.08rem + 0.8rem);
        color: var(--secondary-text-color);
      }

      /* Compact View */
      .compact-header {
        margin-bottom: 12px;
      }

      .compact-header h3 {
        margin: 0;
        font-size: calc(var(--column-size) * 0.15rem + 1rem);
        color: var(--primary-text-color);
      }

      .compact-lessons {
        display: flex;
        flex-direction: column;
        gap: 6px;
      }

      .compact-lesson {
        display: flex;
        gap: 8px;
        padding: 6px 8px;
        background: var(--secondary-background-color);
        border-radius: 4px;
        font-size: calc(var(--column-size) * 0.08rem + 0.75rem);
      }

      .compact-lesson.substitution {
        background: var(--warning-color);
        color: var(--text-primary-color);
      }

      .compact-lesson .time {
        font-weight: bold;
        min-width: 50px;
      }

      .compact-lesson .subject {
        flex: 1;
        font-weight: 500;
      }

      .compact-lesson .teacher,
      .compact-lesson .room {
        color: var(--secondary-text-color);
      }

      /* Error and Loading States */
      .loading, .no-data, .error {
        text-align: center;
        padding: 32px 16px;
        color: var(--secondary-text-color);
      }

      .no-data h3 {
        color: var(--primary-text-color);
        margin-bottom: 8px;
      }

      .no-lessons {
        text-align: center;
        padding: 16px;
        color: var(--secondary-text-color);
        font-style: italic;
      }

      .error {
        color: var(--error-color);
        background: var(--error-color);
        color: white;
        border-radius: 4px;
      }

      .comment {
        font-size: calc(var(--column-size) * 0.06rem + 0.7rem);
        color: var(--accent-color);
        font-style: italic;
        margin-top: 4px;
      }

      /* Responsive breakpoints */
      @container (max-width: 400px) {
        .lesson-subject .full-name,
        .lesson-teacher .full-name,
        .teacher .full-name,
        .subject .full-name {
          display: none;
        }
        
        .lesson-subject .abbreviation,
        .lesson-teacher .abbreviation,
        .teacher .abbreviation,
        .subject .abbreviation {
          display: inline;
        }
        
        .lesson-room,
        .lesson-comment {
          display: none;
        }
      }

      @container (min-width: 600px) {
        .lesson-subject .full-name,
        .lesson-teacher .full-name,
        .teacher .full-name,
        .subject .full-name {
          display: inline;
        }
        
        .lesson-subject .abbreviation,
        .lesson-teacher .abbreviation,
        .teacher .abbreviation,
        .subject .abbreviation {
          display: none;
        }
      }
    `;
  }

  /**
   * Get card size for Home Assistant
   * @returns {number} Card size
   */
  getCardSize() {
    const columnSize = parseInt(this.style.getPropertyValue('--column-size')) || this._getDefaultColumnSize();
    return Math.max(3, Math.min(columnSize, 20));
  }

  /**
   * Cleanup when element is removed
   */
  disconnectedCallback() {
    this._stopResizeObserving();
    if (this._renderTimeout) {
      clearTimeout(this._renderTimeout);
    }
    if (this._resizeTimeout) {
      clearTimeout(this._resizeTimeout);
    }
  }
}

// Register the custom element once, also when an old copy loads it a second time
if (!customElements.get('schulmanager-schedule-card')) {
  customElements.define('schulmanager-schedule-card', SchulmanagerScheduleCard);

  // Register with Home Assistant's card picker
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: 'schulmanager-schedule-card',
    name: 'Schulmanager Schedule Card',
    description: 'Weekly timetable from a Schulmanager Online "This week" sensor'
  });
}
