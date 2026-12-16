#include <lib/gui/eslider.h>
#include <climits>
#include <stdint.h>

eSlider::eSlider(eWidget *parent)
	:eWidget(parent), m_have_border_color(false), m_have_foreground_color(false), m_have_background_color(false),
	m_have_sliderborder_color(false), m_have_sliderforeground_color(false), m_have_sliderborder_width(false),
	m_min(0), m_max(0), m_value(0), m_start(0), m_orientation(orHorizontal), m_orientation_swapped(0),
	m_border_width(0), m_sliderborder_width(0)
{
}

void eSlider::setPixmap(ePtr<gPixmap> &pixmap)
{
	setPixmap(pixmap.operator->());
}

void eSlider::setPixmap(gPixmap *pixmap)
{
	m_pixmap = pixmap;
	event(evtChangedSlider);
}

void eSlider::setBackgroundPixmap(ePtr<gPixmap> &pixmap)
{
	setBackgroundPixmap(pixmap.operator->());
}

void eSlider::setBackgroundPixmap(gPixmap *pixmap)
{
	m_backgroundpixmap = pixmap;
	invalidate();
}

void eSlider::setAlphatest(int alphatest)
{
	setTransparent(alphatest);
}

void eSlider::setBorderWidth(int pixel)
{
	m_border_width=pixel;
	invalidate();
}

void eSlider::setBorderColor(const gRGB &color)
{
	m_border_color=color;
	m_have_border_color=true;
	invalidate();
}

void eSlider::setForegroundColor(const gRGB &color)
{
	m_foreground_color = color;
	m_have_foreground_color = true;
	invalidate();
}

void eSlider::setBackgroundColor(const gRGB &col)
{
	m_background_color = col;
	m_have_background_color = true;
	invalidate();
}

void eSlider::setSliderBorderWidth(int pixel)
{
	m_sliderborder_width = pixel;
	m_have_sliderborder_width = true;
	invalidate();
}

void eSlider::setSliderBorderColor(const gRGB &color)
{
	m_sliderborder_color = color;
	m_have_sliderborder_color = true;
	invalidate();
}

void eSlider::setSliderForegroundColor(const gRGB &color)
{
	m_sliderforeground_color = color;
	m_have_sliderforeground_color = true;
	invalidate();
}

void eSlider::setForegroundGradient(const gRGB &startcolor, const gRGB &midcolor, const gRGB &endcolor, uint8_t direction, bool alphablend, bool fullColor)
{
	m_foreground_gradient_colors = {startcolor, midcolor, endcolor};
	m_foreground_gradient_direction = direction;
	m_foreground_gradient_alphablend = alphablend;
	m_foreground_gradient_fullcolor = fullColor;
	m_foreground_gradient_set = true;
	invalidate();
}

void eSlider::setForegroundGradient(const std::vector<gRGB> &colors, uint8_t direction, bool alphablend, bool fullColor)
{
	m_foreground_gradient_colors = colors;
	m_foreground_gradient_direction = direction;
	m_foreground_gradient_alphablend = alphablend;
	m_foreground_gradient_fullcolor = fullColor;
	m_foreground_gradient_set = true;
	invalidate();
}

void eSlider::setBackgroundGradient(const gRGB &startcolor, const gRGB &midcolor, const gRGB &endcolor, uint8_t direction, bool alphablend)
{
	m_background_gradient_colors = {startcolor, midcolor, endcolor};
	m_background_gradient_direction = direction;
	m_background_gradient_alphablend = alphablend;
	m_background_gradient_set = true;
	invalidate();
}

void eSlider::setBackgroundGradient(const std::vector<gRGB> &colors, uint8_t direction, bool alphablend)
{
	m_background_gradient_colors = colors;
	m_background_gradient_direction = direction;
	m_background_gradient_alphablend = alphablend;
	m_background_gradient_set = true;
	invalidate();
}

void eSlider::setGradientMode(bool explicitMode)
{
	if (m_explicit_gradients != explicitMode)
	{
		m_explicit_gradients = explicitMode;
		invalidate();
	}
}

void eSlider::setScrollbarForegroundGradient(const gRGB &startcolor, const gRGB &midcolor, const gRGB &endcolor, uint8_t direction, bool alphablend, bool fullColor)
{
	setForegroundGradient(startcolor, midcolor, endcolor, direction, alphablend, fullColor);
}

void eSlider::setScrollbarBackgroundGradient(const gRGB &startcolor, const gRGB &midcolor, const gRGB &endcolor, uint8_t direction, bool alphablend)
{
	setBackgroundGradient(startcolor, midcolor, endcolor, direction, alphablend);
}

int eSlider::event(int event, void *data, void *data2)
{
	switch (event)
	{
	case evtPaint:
	{
		ePtr<eWindowStyle> style;

		eSize s(size());
		getStyle(style);
		/* paint background */
		int cornerRadius = getCornerRadius();
		if(!cornerRadius && !m_background_gradient_set) // don't call eWidget paint if radius or gradient
			eWidget::event(evtPaint, data, data2);

		gPainter &painter = *(gPainter*)data2;

		bool drawborder = m_border_width;
		const uint8_t legacyGradientDirection = m_orientation == orHorizontal ? eWidget::GRADIENT_HORIZONTAL : eWidget::GRADIENT_VERTICAL;

		if (m_backgroundpixmap)
		{
			if (cornerRadius)
				painter.setRadius(cornerRadius, getCornerRadiusEdges());
			painter.blit(m_backgroundpixmap, ePoint(0, 0), eRect(), isTransparent() ? gPainter::BT_ALPHABLEND : 0);
		} else if(m_have_background_color && !cornerRadius && !m_background_gradient_set) {
			painter.setBackgroundColor(m_background_color);
			painter.clear();
		}

		if(cornerRadius || m_background_gradient_set)
		{
			if(m_have_background_color) {
				painter.setBackgroundColor(m_background_color);
			}
			painter.setRadius(cornerRadius, getCornerRadiusEdges());

			if (drawborder)
			{
				if (m_have_border_color)
					painter.setBackgroundColor(m_border_color);
				else
				{
					gRGB color = style->getColor(eWindowStyle::styleLabel);
					painter.setBackgroundColor(color);
				}
				painter.drawRectangle(eRect(ePoint(0, 0), size()));
				if(m_background_gradient_set) {
					const uint8_t gradientDirection = m_explicit_gradients ? m_background_gradient_direction : legacyGradientDirection;
					painter.setGradient(m_background_gradient_colors, gradientDirection, m_background_gradient_alphablend, 0);
				}
				else
					painter.setBackgroundColor(m_have_background_color ? m_background_color : gRGB(0, 0, 0));
				painter.setRadius(cornerRadius, getCornerRadiusEdges());
				painter.drawRectangle(eRect(m_border_width, m_border_width, size().width() - m_border_width * 2, size().height() - m_border_width * 2));
				drawborder = false;
			}
			else {
				if (m_background_gradient_set)
				{
					const uint8_t gradientDirection = m_explicit_gradients ? m_background_gradient_direction : legacyGradientDirection;
					painter.setGradient(m_background_gradient_colors, gradientDirection, m_background_gradient_alphablend, 0);
				}
				else if (m_have_background_color)
					painter.setBackgroundColor(m_background_color);
				else
					style->setStyle(painter, eWindowStyle::styleLabel);
				painter.setRadius(cornerRadius, getCornerRadiusEdges());
				painter.drawRectangle(eRect(ePoint(0, 0), size()));
			}
		}

		style->setStyle(painter, eWindowStyle::styleLabel); // TODO - own style

		if (!m_pixmap)
		{
			if (cornerRadius || m_foreground_gradient_set)
			{
				if (m_foreground_gradient_set)
				{
					const uint8_t gradientDirection = m_explicit_gradients ? m_foreground_gradient_direction : legacyGradientDirection;
					const int gradientSize = m_explicit_gradients
						? (gradientDirection == eWidget::GRADIENT_VERTICAL ? s.height() : s.width()) - m_border_width * 2
						: (m_orientation == orHorizontal ? m_currently_filled.extends.size().height() : m_currently_filled.extends.size().width());
					painter.setGradient(m_foreground_gradient_colors, gradientDirection, m_foreground_gradient_alphablend, m_foreground_gradient_fullcolor ? 0 : gradientSize);
				}
				else
				{
					if (m_have_foreground_color)
						painter.setBackgroundColor(m_foreground_color);
				}
				if (cornerRadius)
					painter.setRadius(cornerRadius, getCornerRadiusEdges());
				eRect rect = eRect(m_currently_filled.extends);
				if (m_orientation == orHorizontal)
					rect.setHeight(size().height()-m_border_width*2);
				else
					rect.setWidth(size().width()-m_border_width*2);
				painter.drawRectangle(rect);
			}
			else {
				if (m_have_sliderforeground_color)
				    painter.setForegroundColor(m_sliderforeground_color);
			    else if (m_have_foreground_color)
					painter.setForegroundColor(m_foreground_color);

                painter.fill(m_currently_filled);
			}
		}
		else {
			if (cornerRadius)
				painter.setRadius(cornerRadius, getCornerRadiusEdges());
			painter.blit(m_pixmap, ePoint(0, 0), m_currently_filled.extends, isTransparent() ? gPainter::BT_ALPHABLEND : 0);
		}
		// border
		if(drawborder) {
			if (m_have_sliderborder_color)
				painter.setForegroundColor(m_sliderborder_color);
			else if (m_have_border_color)
				painter.setForegroundColor(m_border_color);

			int border_width;
			if(m_have_sliderborder_width)
				border_width = m_sliderborder_width;
			else
				border_width = m_border_width;
			painter.fill(eRect(0, 0, s.width(), border_width));
			painter.fill(eRect(0, border_width, border_width, s.height() - border_width));
			painter.fill(eRect(border_width, s.height() - border_width, s.width() - border_width, border_width));
			painter.fill(eRect(s.width() - border_width, border_width, border_width, s.height() - border_width));
		}

		return 0;
	}
	case evtChangedSlider:
	{
		gRegion old_currently_filled = m_currently_filled;

		// Calculate the fill area inside the border.  The old code used the
		// progress-axis size for both rectangle dimensions, which made the
		// invalidation region much larger than a non-square slider.
		const int width = size().width();
		const int height = size().height();
		const int maxBorder = (width < height ? width : height) / 2;
		const int borderWidth = m_border_width < 0 ? 0 : (m_border_width > maxBorder ? maxBorder : m_border_width);
		const int pixsize = (m_orientation == orHorizontal ? width : height) - borderWidth * 2;
		const int crossSize = (m_orientation == orHorizontal ? height : width) - borderWidth * 2;

		int64_t startResult = 0;
		int64_t numResult = 0;
		if (m_min < m_max && pixsize > 0)
		{
			const int64_t valRange = (int64_t)m_max - m_min;
			auto ceilDivide = [](int64_t numerator, int64_t denominator) -> int64_t
			{
				int64_t quotient = numerator / denominator;
				if (numerator % denominator > 0)
					++quotient;
				return quotient;
			};
			// The product fits in int64_t: both factors are bounded by the
			// full range of int and the positive widget pixel dimension.
			startResult = ceilDivide((int64_t)pixsize * ((int64_t)m_start - m_min), valRange);
			numResult = ceilDivide((int64_t)pixsize * ((int64_t)m_value - m_start), valRange);
			if (numResult < 0)
				numResult = 0;

			if (m_orientation_swapped)
			{
				const int64_t reversed = (int64_t)pixsize - numResult;
				if ((startResult > 0 && reversed < INT64_MIN + startResult) ||
					(startResult < 0 && reversed > INT64_MAX + startResult))
					startResult = startResult > 0 ? INT64_MIN : INT64_MAX;
				else
					startResult = reversed - startResult;
			}
		}

		// Clip both ends without adding two potentially large values.
		if (startResult < 0)
			startResult = 0;
		if (startResult > pixsize)
			startResult = pixsize;
		if (numResult < 0)
			numResult = 0;
		if (numResult > pixsize - startResult)
			numResult = pixsize - startResult;
		const int startPix = (int)startResult;
		const int numPix = (int)numResult;

		if (m_orientation == orHorizontal)
			m_currently_filled = eRect(startPix + borderWidth, borderWidth, numPix, crossSize);
		else
			m_currently_filled = eRect(borderWidth, startPix + borderWidth, crossSize, numPix);

		const int cornerRadius = getCornerRadius();

		if (cornerRadius || (m_explicit_gradients && m_foreground_gradient_set && m_foreground_gradient_fullcolor))
		{
			invalidate(old_currently_filled);
			invalidate(m_currently_filled);
		}
		else
		{
			// redraw what *was* filled before and now isn't.
			invalidate(m_currently_filled - old_currently_filled);
			// redraw what wasn't filled before and is now.
			invalidate(old_currently_filled - m_currently_filled);
		}

		return 0;
	}
	default:
		return eWidget::event(event, data, data2);
	}
}

void eSlider::setValue(int value)
{
	m_value = value;
	event(evtChangedSlider);
}

void eSlider::setStartEnd(int start, int end, bool pixel)
{
	m_value = end;
	m_start = start;
	m_pixel_mode = pixel;
	event(evtChangedSlider);
}

void eSlider::setOrientation(int orientation, int swapped)
{
	m_orientation = orientation;
	m_orientation_swapped = swapped;
	event(evtChangedSlider);
}

void eSlider::setRange(int min, int max)
{
	m_min = min;
	m_max = max;
	event(evtChangedSlider);
}