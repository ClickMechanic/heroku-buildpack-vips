ARG STACK_VERSION
FROM heroku/heroku:$STACK_VERSION

ENV DEBIAN_FRONTEND noninteractive

# useful build tools ... we need gtk-doc to build orc, since they don't ship
# pre-baked tarballs
RUN apt-get update && apt-get install -y \
  build-essential \
  autoconf \
  automake \
  cmake \
  libtool \
  intltool \
  gtk-doc-tools \
  unzip \
  wget \
  git \
  pkg-config

# heroku buildpacks include some libraries, like tiff and jpeg, as part of the
# run-time platform, and we want to use those libs if we can
#
# see https://devcenter.heroku.com/articles/stack-packages
#
# libgsf needs libxml2
RUN apt-get update && apt-get install -y \
  glib-2.0-dev \
  libexpat-dev \
  librsvg2-dev \
  libpng-dev \
  libjpeg-dev \
  libtiff5-dev \
  libexif-dev \
  liblcms2-dev \
  libxml2-dev \
  libfftw3-dev \
  libpoppler-glib-dev \
  libwebp-dev

# build our stack to this prefix
ARG VIPS_PREFIX=/usr/local/vips

# ld and pkg-config need to pick up packages from this area
ENV LD_LIBRARY_PATH=$VIPS_PREFIX/lib
ENV PKG_CONFIG_PATH=$VIPS_PREFIX/lib/pkgconfig

# build area
WORKDIR /usr/local/src

# Every archive is fetched over HTTPS and must match its pinned SHA-256 before
# it is extracted. When changing a *_VERSION, update the matching *_SHA256.
ARG GIFLIB_VERSION=5.1.4
ARG GIFLIB_URL=https://downloads.sourceforge.net/project/giflib/giflib-5.x
ARG GIFLIB_SHA256=34a7377ba834397db019e8eb122e551a49c98f49df75ec3fcc92b9a794a4f6d1

RUN wget -O giflib-${GIFLIB_VERSION}.tar.gz ${GIFLIB_URL}/giflib-${GIFLIB_VERSION}.tar.gz \
  && echo "${GIFLIB_SHA256}  giflib-${GIFLIB_VERSION}.tar.gz" | sha256sum -c - \
  && tar xf giflib-${GIFLIB_VERSION}.tar.gz \
  && cd giflib-${GIFLIB_VERSION} \
  && ./configure --prefix=$VIPS_PREFIX \
  && make V=0 \
  && make install

ARG ORC_VERSION=0.4.28
ARG ORC_URL=https://gstreamer.freedesktop.org/src/orc
ARG ORC_SHA256=bfcd7c6563b05672386c4eedfc4c0d4a0a12b4b4775b74ec6deb88fc2bcd83ce

RUN wget -O orc-${ORC_VERSION}.tar.xz ${ORC_URL}/orc-${ORC_VERSION}.tar.xz \
  && echo "${ORC_SHA256}  orc-${ORC_VERSION}.tar.xz" | sha256sum -c - \
  && tar xf orc-${ORC_VERSION}.tar.xz \
  && cd orc-${ORC_VERSION} \
  && ./autogen.sh \
  && ./configure --prefix=$VIPS_PREFIX --disable-gtk-doc \
  && make V=0 \
  && make install

ARG GSF_VERSION=1.14.42
ARG GSF_URL=https://download.gnome.org/sources/libgsf
ARG GSF_SHA256=29fffb87b278b3fb1b8ae9138c3b4529c1fce664f1f94297c146a8563df80dc2

RUN wget -O libgsf-${GSF_VERSION}.tar.xz ${GSF_URL}/${GSF_VERSION%.*}/libgsf-${GSF_VERSION}.tar.xz \
  && echo "${GSF_SHA256}  libgsf-${GSF_VERSION}.tar.xz" | sha256sum -c - \
  && tar xf libgsf-${GSF_VERSION}.tar.xz \
  && cd libgsf-${GSF_VERSION} \
  && ./configure --prefix=$VIPS_PREFIX --disable-gtk-doc \
  && make V=0 \
  && make install

ARG DE265_VERSION=1.0.8
ARG DE265_URL=https://github.com/strukturag/libde265/releases/download
ARG DE265_SHA256=24c791dd334fa521762320ff54f0febfd3c09fc978880a8c5fbc40a88f21d905

RUN wget -O libde265-${DE265_VERSION}.tar.gz ${DE265_URL}/v${DE265_VERSION}/libde265-${DE265_VERSION}.tar.gz \
  && echo "${DE265_SHA256}  libde265-${DE265_VERSION}.tar.gz" | sha256sum -c - \
  && tar xf libde265-${DE265_VERSION}.tar.gz \
  && cd libde265-${DE265_VERSION} \
  && ./autogen.sh \
  && ./configure --prefix=$VIPS_PREFIX \
  && make V=0 \
  && make install

ARG HEIF_VERSION=1.10.0
ARG HEIF_URL=https://github.com/strukturag/libheif/releases/download
ARG HEIF_SHA256=ad5af1276f341277dc537b0d19a4193e0833c247b2aacb936e0c5494141533ae

RUN wget -O libheif-${HEIF_VERSION}.tar.gz ${HEIF_URL}/v${HEIF_VERSION}/libheif-${HEIF_VERSION}.tar.gz \
  && echo "${HEIF_SHA256}  libheif-${HEIF_VERSION}.tar.gz" | sha256sum -c - \
  && tar xf libheif-${HEIF_VERSION}.tar.gz \
  && cd libheif-${HEIF_VERSION} \
  && ./configure --prefix=$VIPS_PREFIX \
  && make V=0 \
  && make install

# build.sh overrides VIPS_VERSION and, when set in its environment, VIPS_SHA256
ARG VIPS_VERSION=8.12.1
ARG VIPS_URL=https://github.com/libvips/libvips/releases/download
ARG VIPS_SHA256=474d8439244cd26c504812fd623259f806c32553b38d2a54798c9766135f5a5c

RUN wget -O vips-${VIPS_VERSION}.tar.gz ${VIPS_URL}/v${VIPS_VERSION}/vips-${VIPS_VERSION}.tar.gz \
  && echo "${VIPS_SHA256}  vips-${VIPS_VERSION}.tar.gz" | sha256sum -c - \
  && tar xzf vips-${VIPS_VERSION}.tar.gz \
  && cd vips-${VIPS_VERSION} \
  && ./configure --prefix=$VIPS_PREFIX \
  && make V=0 \
  && make install

# clean the build area ready for packaging
RUN cd $VIPS_PREFIX \
  && rm bin/gif* bin/orc* bin/gsf* bin/batch_* bin/vips-* \
  && rm bin/vipsprofile bin/light_correct bin/shrink_width \
  && strip lib/*.a lib/lib*.so* \
  && rm -rf share/gtk-doc \
  && rm -rf share/man \
  && rm -rf share/thumbnailers

# I don't know why, but I have to bring this in again. Maybe "FROM" resets it?
ARG STACK_VERSION
RUN cd $VIPS_PREFIX \
  && rm -rf build \
  && mkdir build \
  && tar czf "build/heroku-${STACK_VERSION}.tar.gz" bin include lib
